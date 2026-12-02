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
UMKREIS_K = 3  # H3 rings around a hexagon for catchment features; res 9 centres are ~300 m apart -> ~1 km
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
    "restaurants": {"amenity": ["restaurant", "cafe", "bar", "pub"]},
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
            "vbb_haltestellen": 0.20,  # official VBB stops instead of the OSM count
            "einwohner": 0.15,
            "einzelhandel": 0.15,
            "nachtleben": 0.10,
            "schulen_unis": 0.10,
            "buero_arbeitsplaetze": 0.05,
            "-konkurrenz_imbiss": 0.25,
        },
    },
    "lager": {
        "label": "Ich brauche eine neue Lagerhalle für mein Unternehmen",
        "weights": {
            "gewerbe_anteil": 0.40,
            "-autobahn_km": 0.35,
            "lagerhallen": 0.10,
            "-wohn_anteil": 0.15,  # noise conflicts with residents (24/7 operation, trucks)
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


def count_features(hexes: gpd.GeoDataFrame, pois: gpd.GeoDataFrame) -> None:
    """Number of matching OSM objects per hexagon (polygons counted at their centroid)."""
    centroids = pois.geometry.to_crs(METRIC_CRS).centroid.to_crs("EPSG:4326")
    cells = pd.Series([h3.latlng_to_cell(p.y, p.x, H3_RES) for p in centroids], index=pois.index)
    for name, tags in COUNT_TAGS.items():
        counts = cells[matches(pois, tags)].value_counts()
        hexes[name] = hexes["h3"].map(counts).fillna(0).astype(int)
        print(f"  {name}: {int(counts.sum())}")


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


def vbb_feature(hexes: gpd.GeoDataFrame) -> None:
    """Number of distinct VBB stops (stations, not single poles) per hexagon."""
    counts = vbb_stops().groupby("h3")["station"].nunique()
    hexes["vbb_haltestellen"] = hexes["h3"].map(counts).fillna(0).astype(int)
    print(f"  vbb_haltestellen: {hexes['vbb_haltestellen'].sum()}")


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
    total = g["Insgesamt_Bevoelkerung"].where(g["Insgesamt_Bevoelkerung"] > 0)
    for col, src in [("anteil_unter18", "Unter18"), ("anteil_18_29", "a18bis29"), ("anteil_ab65", "a65undaelter")]:
        hexes[col] = hexes["h3"].map((g[src] / total).round(3))  # NaN where no age data was published
    print(f"  age shares: {hexes['anteil_18_29'].notna().mean():.0%} of hexagons have data")


def umkreis_features(hexes: gpd.GeoDataFrame) -> None:
    """Residents within ~1 km (the hexagon plus UMKREIS_K rings), city-wide so district borders don't cut it."""
    pop = zensus_berlin().groupby("h3")["Einwohner"].sum()
    hexes["einwohner_1km"] = [int(sum(pop.get(c, 0) for c in h3.grid_disk(h, UMKREIS_K))) for h in hexes["h3"]]
    print(f"  einwohner_1km: median {hexes['einwohner_1km'].median():,.0f}")


@lru_cache(maxsize=1)
def bodenrichtwerte() -> gpd.GeoDataFrame:
    """Land value zones 01.01.2026 (Gutachterausschuss Berlin, WFS brw2026), EUR/m2, in EPSG:25833."""
    require(BRW_FILE, f"Download {BRW_URL} as geo/daten/bodenrichtwerte/brw2026.geojson")
    return gpd.read_file(BRW_FILE)[["brw", "nutzung", "geometry"]].to_crs(METRIC_CRS)


def bodenrichtwert_feature(hexes: gpd.GeoDataFrame) -> None:
    """Area-weighted mean land value (EUR/m2) of the zones overlapping each hexagon."""
    hex_m = hexes[["h3", "geometry"]].to_crs(METRIC_CRS)
    inter = gpd.overlay(hex_m, bodenrichtwerte(), how="intersection")
    inter["w"] = inter.area
    inter["wv"] = inter["w"] * inter["brw"]
    g = inter.groupby("h3")[["w", "wv"]].sum()
    hexes["bodenrichtwert"] = hexes["h3"].map((g["wv"] / g["w"]).round(0))
    print(f"  bodenrichtwert: median {hexes['bodenrichtwert'].median():,.0f} EUR/m2")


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

    count_features(hexes, pois)
    area_features(hexes, pois)
    autobahn_distance(hexes)
    vbb_feature(hexes)
    zensus_feature(hexes)
    hexes["bezirk"] = bezirk
    add_extra_features(hexes)
    save(hexes, bezirk)


def add_extra_features(hexes: gpd.GeoDataFrame) -> None:
    """Features that need no OSM download (catchment, age, land value) plus the placeholder scores."""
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
    add_extra_features(hexes)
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
