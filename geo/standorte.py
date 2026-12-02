"""Build an H3 hexagon grid with OpenStreetMap features for one Berlin district.

Usage:
    python geo/standorte.py "Friedrichshain-Kreuzberg"
    python geo/standorte.py --all          # every district (slow: one Overpass query each)

Output per district in geo/output/<slug>/:
    hexagone.geojson  hexagons (WGS84) with features + one placeholder score per profile (for the map)
    features.csv      same features without geometry (input for the model)
Plus geo/output/bezirke.json (generated districts) and geo/output/profile.json (user types + weights).

Needs two downloads in geo/daten/ (gitignored, see data/SOURCES.md):
    geo/daten/vbb/GTFS.zip                              VBB timetable (stops.txt)
    geo/daten/zensus/Zensus2022_Bevoelkerungszahl.zip   Zensus 2022 population, 100 m grid
"""

from __future__ import annotations

import argparse
import zipfile
import json
import re
from functools import lru_cache
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import h3
import osmnx as ox
import pandas as pd
from pyproj import Transformer
from shapely.geometry import Polygon

H3_RES = 9  # ~0.1 km2 per hexagon, roughly a few street blocks
METRIC_CRS = "EPSG:25833"  # ETRS89 / UTM 33N, metres; used for areas and distances
OUT_DIR = Path(__file__).parent / "output"

DATA_DIR = Path(__file__).parent / "daten"
GTFS_ZIP = DATA_DIR / "vbb" / "GTFS.zip"
ZENSUS_ZIP = DATA_DIR / "zensus" / "Zensus2022_Bevoelkerungszahl.zip"
ZENSUS_ALTER_ZIP = DATA_DIR / "zensus" / "Alter_in_5_Altersklassen.zip"
BRW_FILE = DATA_DIR / "bodenrichtwerte" / "brw2026.geojson"
BRW_URL = ("https://gdi.berlin.de/services/wfs/brw2026?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature"
           "&TYPENAMES=brw2026:brw2026_vector&OUTPUTFORMAT=application/json&SRSNAME=EPSG:25833")
OSM_POINTS_DIR = DATA_DIR / "osm"  # compact OSM points per district, used for city-wide counts
RADIUS_K = 2  # H3 rings for "_600m" count features (~600 m around the hexagon centre)
UMKREIS_K = 3
GTFS_REF_DATE = "20261209"  # normal Wednesday inside the timetable period (no holiday) for departure counts
DEP_HOURS = (6, 22)  # departures counted from 06:00 to 21:59 -> per hour = count / 16
MIN_PERSONS_SHARE = 50  # minimum residents with age data before age shares are published  # H3 rings around a hexagon for catchment features; res 9 centres are ~300 m apart -> ~1 km
BERLIN_BBOX = (13.0, 52.3, 13.8, 52.7)  # lon/lat, a bit larger than Berlin

# District name -> OSM relation id of the Bezirk (admin_level 9). Looking up by name is not enough:
# six districts share their name with a smaller Ortsteil (e.g. "Mitte" 39 km2 vs. Ortsteil "Mitte" 11 km2).
BEZIRKE = {
    "Mitte": 16347,
    "Friedrichshain-Kreuzberg": 55764,
    "Pankow": 164723,
    "Charlottenburg-Wilmersdorf": 404538,
    "Spandau": 16343,
    "Steglitz-Zehlendorf": 55734,
    "Tempelhof-Schöneberg": 158437,
    "Neukölln": 162902,
    "Treptow-Köpenick": 55754,
    "Marzahn-Hellersdorf": 164712,
    "Lichtenberg": 404554,
    "Reinickendorf": 16334,
}

# Count features: number of OSM objects per hexagon.
COUNT_TAGS: dict[str, dict] = {
    "konkurrenz_imbiss": {"amenity": "fast_food"},  # direct competitors of a döner shop
    "restaurants": {"amenity": ["restaurant", "cafe"]},  # bars/pubs only in nachtleben (no double counting)
    "oepnv_haltestellen": {"public_transport": "platform", "railway": ["station", "halt"]},
    "schulen_unis": {"amenity": ["school", "university", "college"]},
    "einzelhandel": {"shop": True},
    "buero_arbeitsplaetze": {"office": True},
    "nachtleben": {"amenity": ["nightclub", "bar", "pub"]},
    "lagerhallen": {"building": ["warehouse", "industrial"]},  # existing logistics building stock
}

# Area features: share (0..1) of the hexagon covered by these land-use polygons.
AREA_TAGS: dict[str, dict] = {
    "gewerbe_anteil": {"landuse": ["industrial", "commercial"]},
    "wohn_anteil": {"landuse": "residential"},
}

# User types shown in the map. Weights act on features min-max normalised within the district;
# "-" in front of a feature means "less is better" (1 - normalised value).
# Placeholder only: the model will later derive criteria and weights from the user's request.
PROFILE = {
    "doener": {
        "label": "Ich bin ein Dönerladenbesitzer",
        "weights": {
            # demand first, then competition relative to demand (never "few competitors" alone)
            "oepnv_abfahrten_600m_h": 0.25,
            "einwohner_1km": 0.20,
            "anteil_18_29_600m": 0.10,
            "nachtleben_600m": 0.10,
            "einzelhandel_600m": 0.10,
            "-imbiss_je_10k_einwohner_1km": 0.25,
        },
    },
    "lager": {
        "label": "Ich brauche eine neue Lagerhalle für mein Unternehmen",
        "weights": {
            "gewerbe_amtlich_anteil": 0.35,  # official land-value zone use instead of OSM land use
            "-autobahn_km": 0.30,
            "groesste_halle_600m_m2": 0.10,
            "-wohn_anteil": 0.15,  # noise conflicts with residents (24/7 operation, trucks)
            "-bodenrichtwert": 0.10,
        },
    },
}


def slugify(name: str) -> str:
    s = name.lower().replace("ö", "oe").replace("ä", "ae").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def get_district(name: str) -> gpd.GeoDataFrame:
    """District boundary polygon from OSM, looked up by relation id."""
    if name not in BEZIRKE:
        raise ValueError(f"Unknown district {name!r}. Choose one of: {', '.join(BEZIRKE)}")
    return ox.geocode_to_gdf(f"R{BEZIRKE[name]}", by_osmid=True)


def build_hexagons(district: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Cover the district polygon with H3 cells."""
    geom = district.geometry.union_all()
    rows = []
    for c in h3.geo_to_cells(geom, H3_RES):
        # h3 returns (lat, lng); shapely needs (lng, lat)
        boundary = [(lng, lat) for lat, lng in h3.cell_to_boundary(c)]
        rows.append({"h3": c, "geometry": Polygon(boundary)})
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def merged_tags() -> dict:
    """Union of all tag dicts, so OSM is queried once per district instead of once per feature."""
    merged: dict = {}
    for tags in [*COUNT_TAGS.values(), *AREA_TAGS.values()]:
        for key, val in tags.items():
            if val is True or merged.get(key) is True:
                merged[key] = True
            else:
                vals = [val] if isinstance(val, str) else list(val)
                merged[key] = sorted(set(merged.get(key, [])) | set(vals))
    return merged


def matches(pois: gpd.GeoDataFrame, tags: dict) -> pd.Series:
    """Rows of pois that match any key/value pair in tags (same semantics as OSMnx)."""
    mask = pd.Series(False, index=pois.index)
    for key, val in tags.items():
        if key not in pois.columns:
            continue
        if val is True:
            mask |= pois[key].notna()
        else:
            vals = [val] if isinstance(val, str) else val
            mask |= pois[key].isin(vals)
    return mask


def osm_features(district: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """All OSM objects for the district in one query.

    Queries the district's bounding box (a detailed boundary polygon makes the request too large for
    Overpass: HTTP 413 for big districts like Spandau) and then keeps only objects touching the district.
    """
    poly = district.geometry.union_all()
    pois = ox.features_from_bbox(tuple(poly.bounds), merged_tags())
    return pois[pois.intersects(poly)]


def save_osm_points(bezirk: str, pois: gpd.GeoDataFrame) -> None:
    """Store one row per OSM object (id, H3 cell of its centroid, which count features it feeds)."""
    centroids = pois.geometry.to_crs(METRIC_CRS).centroid.to_crs("EPSG:4326")
    pts = pd.DataFrame({"osm_id": [f"{e}/{i}" for e, i in pois.index],
                        "h3": [h3.latlng_to_cell(p.y, p.x, H3_RES) for p in centroids]})
    for name, tags in COUNT_TAGS.items():
        pts[name] = matches(pois, tags).to_numpy()
    # building footprint (0 for points/lines), used for warehouse floor area
    pts["flaeche_m2"] = pois.geometry.to_crs(METRIC_CRS).area.round(0).to_numpy()
    pts = pts[pts[list(COUNT_TAGS)].any(axis=1)]
    OSM_POINTS_DIR.mkdir(parents=True, exist_ok=True)
    pts.to_csv(OSM_POINTS_DIR / f"{slugify(bezirk)}_punkte.csv", index=False)
    citywide_counts.cache_clear()
    warehouse_halls.cache_clear()


def osm_points_from_cache(bezirk: str) -> None:
    """Rebuild the points file from the OSMnx response cache only (never hits Overpass)."""
    district = get_district(bezirk)
    poly = district.geometry.union_all()
    def offline(*_args, **_kwargs):
        raise ConnectionError("cache only")

    # Block HTTP (not the URL: it is part of the cache key), so a cache miss fails fast instead of downloading
    with patch("requests.get", offline), patch("requests.post", offline):
        for query in (lambda: ox.features_from_polygon(poly, merged_tags()),  # how early runs queried
                      lambda: osm_features(district)):                        # current bbox query
            try:
                pois = query()
                save_osm_points(bezirk, pois[pois.intersects(poly)])
                return
            except Exception:
                continue
        raise RuntimeError(f"No cached OSM data for {bezirk}; run without --enrich to download it.")


@lru_cache(maxsize=1)
def citywide_counts() -> pd.DataFrame:
    """Count features per H3 cell for all of Berlin (objects near district borders counted once, in the right cell)."""
    files = sorted(OSM_POINTS_DIR.glob("*_punkte.csv"))
    if len(files) < len(BEZIRKE):
        print(f"  !! only {len(files)}/{len(BEZIRKE)} districts have OSM points; border counts may be low")
    pts = pd.concat(pd.read_csv(f) for f in files).drop_duplicates("osm_id")
    return pts.groupby("h3")[list(COUNT_TAGS)].sum()


@lru_cache(maxsize=1)
def warehouse_halls() -> pd.DataFrame:
    """Per H3 cell: total and largest footprint of OSM buildings tagged warehouse/industrial (m2)."""
    pts = pd.concat(pd.read_csv(f) for f in sorted(OSM_POINTS_DIR.glob("*_punkte.csv"))).drop_duplicates("osm_id")
    halls = pts[pts["lagerhallen"] & (pts["flaeche_m2"] > 0)]
    return halls.groupby("h3")["flaeche_m2"].agg(["sum", "max"])


def hall_features(hexes: gpd.GeoDataFrame) -> None:
    """Existing warehouse/industrial floor space: a proxy for where large halls stand (NOT available space)."""
    halls = warehouse_halls()
    hexes["lagerflaeche_m2"] = hexes["h3"].map(halls["sum"]).fillna(0).astype(int)
    hexes["lagerflaeche_600m_m2"] = disk_sum(halls["sum"], hexes["h3"], RADIUS_K)
    hexes["groesste_halle_600m_m2"] = [
        int(max((halls["max"].get(c, 0) for c in h3.grid_disk(h, RADIUS_K)), default=0)) for h in hexes["h3"]]
    print(f"  halls: {(hexes['groesste_halle_600m_m2'] >= 2000).sum()} hexagons with a hall >= 2000 m2 within 600 m")


@lru_cache(maxsize=1)
def vbb_departures() -> pd.Series:
    """Departures per hour (06-22h) per VBB stop on GTFS_REF_DATE, Berlin stops only. Cached as a small CSV."""
    cache = DATA_DIR / "vbb" / f"abfahrten_{GTFS_REF_DATE}.csv"
    if cache.exists():
        return pd.read_csv(cache, dtype={"stop_id": str}).set_index("stop_id")["abfahrten_h"]
    require(GTFS_ZIP, "Download the VBB GTFS.zip into geo/daten/vbb/")
    day = int(GTFS_REF_DATE)
    weekday = pd.Timestamp(GTFS_REF_DATE).day_name().lower()
    with zipfile.ZipFile(GTFS_ZIP) as z:
        cal = pd.read_csv(z.open("calendar.txt"))
        active = set(cal[(cal[weekday] == 1) & (cal["start_date"] <= day) & (cal["end_date"] >= day)]["service_id"])
        cd = pd.read_csv(z.open("calendar_dates.txt"))
        cd = cd[cd["date"] == day]
        active = (active | set(cd[cd["exception_type"] == 1]["service_id"])) - set(cd[cd["exception_type"] == 2]["service_id"])
        trips = pd.read_csv(z.open("trips.txt"), usecols=["trip_id", "service_id"])
        active_trips = set(trips[trips["service_id"].isin(active)]["trip_id"])
        berlin_stops = set(vbb_stops()["stop_id"])
        parts = []
        # stop_times.txt is ~390 MB: read in chunks and keep only what we count
        for ch in pd.read_csv(z.open("stop_times.txt"), usecols=["trip_id", "stop_id", "pickup_type", "departure_time"],
                              dtype={"stop_id": str, "departure_time": str}, chunksize=2_000_000):
            ch = ch[ch["trip_id"].isin(active_trips) & ch["stop_id"].isin(berlin_stops) & (ch["pickup_type"].fillna(0) != 1)]
            hour = ch["departure_time"].str.split(":", n=1).str[0].astype(int)  # times are not zero-padded
            ch = ch[(hour >= DEP_HOURS[0]) & (hour < DEP_HOURS[1])]
            parts.append(ch["stop_id"].value_counts())
    dep = (pd.concat(parts).groupby(level=0).sum() / (DEP_HOURS[1] - DEP_HOURS[0])).round(1).rename("abfahrten_h")
    dep.rename_axis("stop_id").reset_index().to_csv(cache, index=False)
    print(f"  departures: {len(active_trips):,} trips on {GTFS_REF_DATE}, {dep.sum():,.0f} departures/h in Berlin")
    return dep


def oepnv_features(hexes: gpd.GeoDataFrame) -> None:
    """Public transport departures per hour (weekday 06-22h) in the hexagon and within ~600 m."""
    stops = vbb_stops()[["stop_id", "h3"]]
    per_cell = stops.assign(d=stops["stop_id"].map(vbb_departures()).fillna(0)).groupby("h3")["d"].sum()
    hexes["oepnv_abfahrten_h"] = hexes["h3"].map(per_cell).fillna(0).round(1)
    hexes["oepnv_abfahrten_600m_h"] = [round(float(sum(per_cell.get(c, 0) for c in h3.grid_disk(h, RADIUS_K))), 1)
                                       for h in hexes["h3"]]
    print(f"  oepnv_abfahrten_600m_h: median {hexes['oepnv_abfahrten_600m_h'].median():.0f}")


def disk_sum(series: pd.Series, cells: pd.Series, k: int) -> list[int]:
    """Sum of a per-cell series over each cell and its k rings."""
    return [int(sum(series.get(c, 0) for c in h3.grid_disk(h, k))) for h in cells]


def count_features(hexes: gpd.GeoDataFrame) -> None:
    """Per hexagon and within ~600 m: OSM counts (city-wide) and distinct VBB stops."""
    counts = citywide_counts()
    for name in COUNT_TAGS:
        hexes[name] = hexes["h3"].map(counts[name]).fillna(0).astype(int)
        hexes[f"{name}_600m"] = disk_sum(counts[name], hexes["h3"], RADIUS_K)
    stations = vbb_stops().groupby("h3")["station"].agg(set)
    hexes["vbb_haltestellen"] = [len(stations.get(h, ())) for h in hexes["h3"]]
    hexes["vbb_haltestellen_600m"] = [
        len(set().union(*(stations.get(c, set()) for c in h3.grid_disk(h, RADIUS_K)))) for h in hexes["h3"]]
    print(f"  counts (city-wide, own + 600 m): imbiss {hexes['konkurrenz_imbiss'].sum()}, "
          f"median imbiss_600m {hexes['konkurrenz_imbiss_600m'].median():.0f}")


def area_features(hexes: gpd.GeoDataFrame, pois: gpd.GeoDataFrame) -> None:
    """Share of each hexagon covered by the given land-use polygons."""
    hex_m = hexes[["h3", "geometry"]].to_crs(METRIC_CRS)
    hex_area = hex_m.set_index("h3").area
    for name, tags in AREA_TAGS.items():
        polys = pois[matches(pois, tags) & pois.geom_type.isin(["Polygon", "MultiPolygon"])]
        if polys.empty:
            hexes[name] = 0.0
            continue
        # dissolve first so overlapping polygons are not counted twice
        land = gpd.GeoDataFrame(geometry=[polys.to_crs(METRIC_CRS).union_all()], crs=METRIC_CRS)
        inter = gpd.overlay(hex_m, land, how="intersection")
        covered = inter.set_index("h3").area.groupby(level=0).sum()
        hexes[name] = (hexes["h3"].map(covered).fillna(0) / hexes["h3"].map(hex_area)).clip(0, 1).round(3)
        print(f"  {name}: mean {hexes[name].mean():.2f}")


@lru_cache(maxsize=1)
def motorway_junctions() -> gpd.GeoDataFrame:
    """All Autobahn junctions in and around Berlin (queried once, cached)."""
    # Buffered Berlin bbox so junctions just outside the city border (e.g. on the A10 ring) count too
    j = ox.features_from_bbox((13.0, 52.3, 13.8, 52.7), {"highway": "motorway_junction"})
    return j[["geometry"]].to_crs(METRIC_CRS)


def autobahn_distance(hexes: gpd.GeoDataFrame) -> None:
    """Straight-line distance (km) from each hexagon centre to the nearest Autobahn junction."""
    centres = hexes[["h3", "geometry"]].to_crs(METRIC_CRS)
    centres["geometry"] = centres.centroid
    near = gpd.sjoin_nearest(centres, motorway_junctions(), distance_col="dist_m")
    dist = near.groupby("h3")["dist_m"].min()
    hexes["autobahn_km"] = (hexes["h3"].map(dist) / 1000).round(2)
    print(f"  autobahn_km: median {hexes['autobahn_km'].median():.1f}")


def require(path: Path, how: str) -> None:
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing. {how}")


@lru_cache(maxsize=1)
def vbb_stops() -> pd.DataFrame:
    """VBB boarding points (poles/platforms) inside the Berlin bbox, with a station id."""
    require(GTFS_ZIP, "Download https://unternehmen.vbb.de/fileadmin/user_upload/VBB/Dokumente/"
                      "API-Datensaetze/gtfs-mastscharf/GTFS.zip into geo/daten/vbb/")
    with zipfile.ZipFile(GTFS_ZIP) as z, z.open("stops.txt") as f:
        stops = pd.read_csv(f, usecols=["stop_id", "stop_lat", "stop_lon", "location_type", "parent_station"],
                            dtype={"stop_id": str, "parent_station": str})
    lon0, lat0, lon1, lat1 = BERLIN_BBOX
    stops = stops[(stops["location_type"].fillna(0) == 0)
                  & stops["stop_lon"].between(lon0, lon1) & stops["stop_lat"].between(lat0, lat1)].copy()
    # "mastscharf" = one row per pole/platform; group them into stations via parent_station
    stops["station"] = stops["parent_station"].fillna(stops["stop_id"])
    stops["h3"] = [h3.latlng_to_cell(la, lo, H3_RES) for la, lo in zip(stops["stop_lat"], stops["stop_lon"])]
    return stops


def zensus_grid(zip_path: Path, member_part: str, columns: list[str], cache_name: str, url: str) -> pd.DataFrame:
    """Read a Germany-wide Zensus 2022 100 m CSV once, keep Berlin, add the H3 cell, cache the small result."""
    cache = DATA_DIR / "zensus" / cache_name
    if cache.exists():
        return pd.read_csv(cache)
    require(zip_path, f"Download {url} into geo/daten/zensus/")
    to_laea = Transformer.from_crs("EPSG:4326", "EPSG:3035", always_xy=True)
    x0, y0 = to_laea.transform(BERLIN_BBOX[0], BERLIN_BBOX[1])
    x1, y1 = to_laea.transform(BERLIN_BBOX[2], BERLIN_BBOX[3])
    with zipfile.ZipFile(zip_path) as z:
        member = next(n for n in z.namelist() if member_part in n and n.endswith(".csv"))
        with z.open(member) as f:
            grid = pd.read_csv(f, sep=";", usecols=["x_mp_100m", "y_mp_100m", *columns])
    grid = grid[grid["x_mp_100m"].between(min(x0, x1), max(x0, x1))
                & grid["y_mp_100m"].between(min(y0, y1), max(y0, y1))].copy()
    for c in columns:  # "–" = suppressed for privacy -> missing
        grid[c] = pd.to_numeric(grid[c], errors="coerce")
    lon, lat = Transformer.from_crs("EPSG:3035", "EPSG:4326", always_xy=True).transform(
        grid["x_mp_100m"].to_numpy(), grid["y_mp_100m"].to_numpy())
    grid["h3"] = [h3.latlng_to_cell(la, lo, H3_RES) for la, lo in zip(lat, lon)]
    grid[["h3", *columns]].to_csv(cache, index=False)
    return grid[["h3", *columns]]


@lru_cache(maxsize=1)
def zensus_alter() -> pd.DataFrame:
    """Zensus 2022 age classes per 100 m cell (Berlin)."""
    return zensus_grid(ZENSUS_ALTER_ZIP, "100m-Gitter",
                       ["Insgesamt_Bevoelkerung", "Unter18", "a18bis29", "a30bis49", "a50bis64", "a65undaelter"],
                       "berlin_alter_100m.csv",
                       "https://www.destatis.de/static/DE/zensus/gitterdaten/Alter_in_5_Altersklassen.zip")


def alter_features(hexes: gpd.GeoDataFrame) -> None:
    """Shares of under-18, 18-29 and 65+ residents per hexagon (only cells with published age data)."""
    a = zensus_alter().dropna(subset=["Unter18", "a18bis29", "a65undaelter"])
    g = a.groupby("h3")[["Insgesamt_Bevoelkerung", "Unter18", "a18bis29", "a65undaelter"]].sum()
    # shares from very few people are noise (e.g. one student dorm -> 80 % aged 18-29): need >= MIN_PERSONS_SHARE
    total = g["Insgesamt_Bevoelkerung"].where(g["Insgesamt_Bevoelkerung"] >= MIN_PERSONS_SHARE)
    pairs = [("anteil_unter18", "Unter18"), ("anteil_18_29", "a18bis29"), ("anteil_ab65", "a65undaelter")]
    for col, src in pairs:
        hexes[col] = hexes["h3"].map((g[src] / total).round(3))  # NaN where no age data was published
    # Same shares over ~600 m (city-wide): far fewer gaps and less noise than a single hexagon
    tot600 = pd.Series(disk_sum(g["Insgesamt_Bevoelkerung"], hexes["h3"], RADIUS_K), index=hexes.index)
    for col, src in pairs:
        part = pd.Series(disk_sum(g[src], hexes["h3"], RADIUS_K), index=hexes.index)
        hexes[f"{col}_600m"] = (part / tot600.where(tot600 >= MIN_PERSONS_SHARE)).round(3)
    print(f"  age shares: {hexes['anteil_18_29'].notna().mean():.0%} of hexagons have data")


def umkreis_features(hexes: gpd.GeoDataFrame) -> None:
    """Residents within ~1 km (the hexagon plus UMKREIS_K rings), city-wide so district borders don't cut it."""
    pop = zensus_berlin().groupby("h3")["Einwohner"].sum()
    hexes["einwohner_1km"] = [int(sum(pop.get(c, 0) for c in h3.grid_disk(h, UMKREIS_K))) for h in hexes["h3"]]
    print(f"  einwohner_1km: median {hexes['einwohner_1km'].median():,.0f}")

    # Competition relative to demand: fast-food outlets per 10,000 residents within ~1 km.
    # "Few competitors" alone rewards empty areas (no competitors because no customers); this does not.
    imbiss_1km = disk_sum(citywide_counts()["konkurrenz_imbiss"], hexes["h3"], UMKREIS_K)
    pop1 = hexes["einwohner_1km"].where(hexes["einwohner_1km"] >= 1000)  # too few residents -> no meaningful ratio
    hexes["imbiss_je_10k_einwohner_1km"] = (pd.Series(imbiss_1km, index=hexes.index) / pop1 * 10_000).round(1)


@lru_cache(maxsize=1)
def bodenrichtwerte() -> gpd.GeoDataFrame:
    """Land value zones 01.01.2026 (Gutachterausschuss Berlin, WFS brw2026), EUR/m2, in EPSG:25833."""
    require(BRW_FILE, f"Download {BRW_URL} as geo/daten/bodenrichtwerte/brw2026.geojson")
    zones = gpd.read_file(BRW_FILE)[["brw", "nutzung", "geometry"]].to_crs(METRIC_CRS)
    return flatten_zones(zones)


def flatten_zones(zones: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Remove overlaps: where zones overlap, the smaller (more specific) zone applies.

    The layer has ~200 km2 of overlaps, e.g. a palace garden (special use) or allotments lying on top of a large
    commercial zone. Without this, such places would count as 100 % commercial land.
    """
    zones = zones.assign(_area=zones.area).sort_values("_area").reset_index(drop=True)
    tree = zones.sindex
    geoms = []
    for i, g in enumerate(zones.geometry):
        smaller = [j for j in tree.query(g, predicate="intersects") if j < i]
        if smaller:
            g = g.difference(zones.geometry.iloc[smaller].union_all())
        geoms.append(g)
    flat = zones.drop(columns="_area").set_geometry(gpd.GeoSeries(geoms, crs=zones.crs))
    return flat[~flat.is_empty]


def bodenrichtwert_feature(hexes: gpd.GeoDataFrame) -> None:
    """Area-weighted mean land value (EUR/m2) of the zones overlapping each hexagon."""
    hex_m = hexes[["h3", "geometry"]].to_crs(METRIC_CRS)
    inter = gpd.overlay(hex_m, bodenrichtwerte(), how="intersection")
    inter["w"] = inter.area
    inter["wv"] = inter["w"] * inter["brw"]
    g = inter.groupby("h3")[["w", "wv"]].sum()
    hexes["bodenrichtwert"] = hexes["h3"].map((g["wv"] / g["w"]).round(0))
    print(f"  bodenrichtwert: median {hexes['bodenrichtwert'].median():,.0f} EUR/m2")

    # Official predominant use of each land value zone (Gutachterausschuss), as share of the hexagon area.
    # "Gewerb" matches G - Gewerbe, Gewerbliche Baufläche, Gp - Gewerbe produzierend (not GB - Gemeinbedarf).
    hex_area = hex_m.set_index("h3").area
    # bauland = land for buildings that a business could use: residential, mixed/core, commercial
    # (not GB Gemeinbedarf, special use, allotments, cemeteries, sports grounds, forest, farmland, water)
    bauland = r"^(W|W-EFH|M1|M2|G|Gp|G-GD|G-FZT) "
    for col, pattern in [("gewerbe_amtlich_anteil", "Gewerb"), ("kern_misch_anteil", r"^M[12] "),
                         ("bauland_anteil", bauland)]:
        covered = inter[inter["nutzung"].str.contains(pattern, regex=True, na=False)].groupby("h3")["w"].sum()
        hexes[col] = (hexes["h3"].map(covered).fillna(0) / hexes["h3"].map(hex_area)).clip(0, 1).round(3)
    print(f"  gewerbe_amtlich_anteil: {(hexes['gewerbe_amtlich_anteil'] > 0.5).sum()} hexagons > 50 %")


@lru_cache(maxsize=1)
def zensus_berlin() -> pd.DataFrame:
    """Zensus 2022 population per 100 m cell inside the Berlin bbox, with the H3 cell of its centre."""
    cache = DATA_DIR / "zensus" / "berlin_100m.csv"
    if cache.exists():
        return pd.read_csv(cache)
    require(ZENSUS_ZIP, "Download https://www.destatis.de/static/DE/zensus/gitterdaten/"
                        "Zensus2022_Bevoelkerungszahl.zip into geo/daten/zensus/")
    # Germany-wide file (~150 MB): read once, keep only Berlin, cache the small result
    to_laea = Transformer.from_crs("EPSG:4326", "EPSG:3035", always_xy=True)
    x0, y0 = to_laea.transform(BERLIN_BBOX[0], BERLIN_BBOX[1])
    x1, y1 = to_laea.transform(BERLIN_BBOX[2], BERLIN_BBOX[3])
    with zipfile.ZipFile(ZENSUS_ZIP) as z, z.open("Zensus2022_Bevoelkerungszahl_100m-Gitter.csv") as f:
        grid = pd.read_csv(f, sep=";", usecols=["x_mp_100m", "y_mp_100m", "Einwohner"])
    grid = grid[grid["x_mp_100m"].between(min(x0, x1), max(x0, x1))
                & grid["y_mp_100m"].between(min(y0, y1), max(y0, y1))].copy()
    grid["Einwohner"] = pd.to_numeric(grid["Einwohner"], errors="coerce").fillna(0)
    lon, lat = Transformer.from_crs("EPSG:3035", "EPSG:4326", always_xy=True).transform(
        grid["x_mp_100m"].to_numpy(), grid["y_mp_100m"].to_numpy())
    grid["h3"] = [h3.latlng_to_cell(la, lo, H3_RES) for la, lo in zip(lat, lon)]
    grid[["h3", "Einwohner"]].to_csv(cache, index=False)
    return grid[["h3", "Einwohner"]]


def zensus_feature(hexes: gpd.GeoDataFrame) -> None:
    """Residents per hexagon: sum of the 100 m Zensus cells whose centre lies in it."""
    pop = zensus_berlin().groupby("h3")["Einwohner"].sum()
    hexes["einwohner"] = hexes["h3"].map(pop).fillna(0).astype(int)
    print(f"  einwohner: {hexes['einwohner'].sum():,}")


def placeholder_score(hexes: gpd.GeoDataFrame, weights: dict[str, float]) -> pd.Series:
    """Weighted sum of min-max normalised features, rescaled to 0-100. The model replaces this later."""
    raw = pd.Series(0.0, index=hexes.index)
    for feat, w in weights.items():
        invert = feat.startswith("-")
        col = hexes[feat.lstrip("-")].astype(float)
        col = col.fillna(col.median())  # missing data -> neutral, not "best" or "worst"
        span = col.max() - col.min()
        norm = (col - col.min()) / span if span > 0 else col * 0.0
        raw += w * (1 - norm if invert else norm)
    span = raw.max() - raw.min()
    return ((raw - raw.min()) / span * 100).round(1) if span > 0 else raw * 0


def process(bezirk: str) -> None:
    print(f"== {bezirk}", flush=True)
    district = get_district(bezirk)
    hexes = build_hexagons(district)
    print(f"  {len(hexes)} hexagons (res {H3_RES}); downloading OSM features ...", flush=True)
    pois = osm_features(district)
    print(f"  {len(pois)} OSM objects", flush=True)

    save_osm_points(bezirk, pois)
    area_features(hexes, pois)
    autobahn_distance(hexes)
    zensus_feature(hexes)
    hexes["bezirk"] = bezirk
    add_extra_features(hexes)
    save(hexes, bezirk)


# Features from the generic POI tables (geo/pois.py). Only amenity=* is used: healthcare=* mostly tags the same
# practice again and would double count.
POI_FEATURES = {
    "kitas_600m": ["amenity=kindergarten", "amenity=childcare"],
    "gesundheit_600m": ["amenity=doctors", "amenity=dentist", "amenity=pharmacy", "amenity=clinic", "amenity=hospital"],
    "hochschulen_600m": ["amenity=university", "amenity=college"],
}


@lru_cache(maxsize=1)
def poi_counts() -> pd.DataFrame:
    """Per H3 cell and POI_FEATURES group: number of objects, from all districts' pois.csv."""
    files = sorted(OUT_DIR.glob("*/pois.csv"))
    require(OUT_DIR / "poi_kategorien.csv", "Run python geo/pois.py --all first")
    allp = pd.concat(pd.read_csv(f) for f in files)
    out = pd.DataFrame(index=pd.Index(allp["h3"].unique(), name="h3"))
    for feat, cats in POI_FEATURES.items():
        out[feat] = allp[allp["kategorie"].isin(cats)].groupby("h3")["anzahl"].sum()
    return out.fillna(0)


def poi_features(hexes: gpd.GeoDataFrame) -> None:
    """Kitas, health care and universities within ~600 m (social infrastructure, research nearby)."""
    counts = poi_counts()
    for feat in POI_FEATURES:
        hexes[feat] = disk_sum(counts[feat], hexes["h3"], RADIUS_K)


VERKEHR_DIR = DATA_DIR / "verkehr"
VERKEHR_URL = ("https://gdi.berlin.de/services/wfs/verkehrsmengen_2023?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature"
               "&TYPENAMES=verkehrsmengen_2023:dtvw2023{mode}&OUTPUTFORMAT=application/json&SRSNAME=EPSG:25833")
PARKING_FILE = DATA_DIR / "osm" / "parkplaetze_berlin.geojson"


def verkehr_features(hexes: gpd.GeoDataFrame) -> None:
    """Busiest counted road in the hexagon: cars and bicycles per weekday (Verkehrsmengen DTVw 2023, main roads only)."""
    hex_m = hexes[["h3", "geometry"]].to_crs(METRIC_CRS)
    for mode, col, out in [("kfz", "dtvw_kfz", "verkehr_kfz_tag"), ("rad", "dtvw_rad", "verkehr_rad_tag")]:
        f = VERKEHR_DIR / f"dtvw2023{mode}.geojson"
        require(f, f"Download {VERKEHR_URL.format(mode=mode)} as {f}")
        roads = gpd.read_file(f)[[col, "geometry"]].to_crs(METRIC_CRS)
        j = gpd.sjoin(hex_m, roads, predicate="intersects")
        hexes[out] = hexes["h3"].map(j.groupby("h3")[col].max()).fillna(0).astype(int)  # 0 = no counted main road
    print(f"  verkehr_kfz_tag: {(hexes['verkehr_kfz_tag'] > 0).mean():.0%} of hexagons touch a counted main road")


@lru_cache(maxsize=1)
def parking_cells() -> pd.DataFrame:
    """Public/customer parking (OSM amenity=parking, not access=private/no) per H3 cell: count and area in m2."""
    require(PARKING_FILE, "Download OSM amenity=parking for the Berlin bbox (one Overpass query) into geo/daten/osm/")
    pk = gpd.read_file(PARKING_FILE)
    if "access" in pk.columns:
        pk = pk[~pk["access"].isin(["private", "no"])]
    pk = pk.to_crs(METRIC_CRS)
    area = pk.area.where(pk.geom_type != "Point", 0)
    c = pk.centroid.to_crs("EPSG:4326")
    df = pd.DataFrame({"h3": [h3.latlng_to_cell(p.y, p.x, H3_RES) for p in c], "area": area.to_numpy()})
    return df.groupby("h3").agg(anzahl=("area", "size"), flaeche=("area", "sum"))


def parking_features(hexes: gpd.GeoDataFrame) -> None:
    """Public parking lots within ~600 m: number and total area (on-street parking is not in the data)."""
    pc = parking_cells()
    hexes["parkplaetze_600m"] = disk_sum(pc["anzahl"], hexes["h3"], RADIUS_K)
    hexes["parkflaeche_600m_m2"] = disk_sum(pc["flaeche"], hexes["h3"], RADIUS_K)


def add_extra_features(hexes: gpd.GeoDataFrame) -> None:
    """Features that need no new OSM download (city-wide counts, catchment, age, land value) plus placeholder scores."""
    count_features(hexes)
    hall_features(hexes)
    oepnv_features(hexes)
    poi_features(hexes)
    verkehr_features(hexes)
    if PARKING_FILE.exists():
        parking_features(hexes)
    umkreis_features(hexes)
    alter_features(hexes)
    bodenrichtwert_feature(hexes)
    for key, prof in PROFILE.items():
        hexes[f"score_{key}"] = placeholder_score(hexes, prof["weights"])


def save(hexes: gpd.GeoDataFrame, bezirk: str) -> None:
    out = OUT_DIR / slugify(bezirk)
    out.mkdir(parents=True, exist_ok=True)
    # keep bezirk and scores at the end so the column order stays readable
    cols = [c for c in hexes.columns if c not in ("bezirk", "geometry") and not c.startswith("score_")]
    hexes = hexes[[*cols, *[c for c in hexes.columns if c.startswith("score_")], "bezirk", "geometry"]]
    hexes.to_file(out / "hexagone.geojson", driver="GeoJSON")
    hexes.drop(columns="geometry").to_csv(out / "features.csv", index=False)
    print(f"  -> {out}", flush=True)


def enrich(bezirk: str) -> None:
    """Recompute only the non-OSM features for an already generated district (fast, no Overpass)."""
    print(f"== {bezirk} (enrich)", flush=True)
    hexes = gpd.read_file(OUT_DIR / slugify(bezirk) / "hexagone.geojson")
    add_extra_features(hexes)  # needs the OSM points files of all districts (built in main)
    save(hexes, bezirk)


def write_index() -> None:
    """Districts and user profiles for the map's dropdowns."""
    done = [{"name": b, "slug": slugify(b)} for b in BEZIRKE
            if (OUT_DIR / slugify(b) / "hexagone.geojson").exists()]
    (OUT_DIR / "bezirke.json").write_text(json.dumps(done, ensure_ascii=False, indent=2))
    (OUT_DIR / "profile.json").write_text(json.dumps(PROFILE, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("bezirk", nargs="?", default="Friedrichshain-Kreuzberg")
    parser.add_argument("--all", action="store_true", help="process all 12 districts")
    parser.add_argument("--missing", action="store_true", help="with --all: skip districts already generated")
    parser.add_argument("--enrich", action="store_true",
                        help="only recompute catchment/age/land-value features and scores (no OSM download)")
    args = parser.parse_args()

    ox.settings.use_cache = True  # cache OSM responses in ./cache
    ox.settings.requests_timeout = 600
    if args.enrich:  # city-wide counts need every district's OSM points; rebuild missing ones from the cache
        for b in BEZIRKE:
            if not (OSM_POINTS_DIR / f"{slugify(b)}_punkte.csv").exists():
                print(f"  building OSM points for {b} from cache", flush=True)
                osm_points_from_cache(b)
    for b in BEZIRKE if args.all else [args.bezirk]:
        if args.missing and (OUT_DIR / slugify(b) / "hexagone.geojson").exists():
            continue
        try:
            enrich(b) if args.enrich else process(b)
        except Exception as e:  # keep going so one failing district doesn't stop --all
            print(f"  !! {b} failed: {e}", flush=True)
        write_index()


if __name__ == "__main__":
    main()
