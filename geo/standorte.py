"""Build an H3 hexagon grid with OpenStreetMap features for one Berlin district.

Usage:
    python geo/standorte.py "Friedrichshain-Kreuzberg"
    python geo/standorte.py --all          # every district (slow: one Overpass query each)

Output per district in geo/output/<slug>/:
    hexagone.geojson  hexagons (WGS84) with features + one placeholder score per profile (for the map)
    features.csv      same features without geometry (input for the model)
Plus geo/output/bezirke.json (generated districts) and geo/output/profile.json (user types + weights).
"""

from __future__ import annotations

import argparse
import json
import re
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import h3
import osmnx as ox
import pandas as pd
from shapely.geometry import Polygon

H3_RES = 9  # ~0.1 km2 per hexagon, roughly a few street blocks
METRIC_CRS = "EPSG:25833"  # ETRS89 / UTM 33N, metres; used for areas and distances
OUT_DIR = Path(__file__).parent / "output"

BEZIRKE = [
    "Mitte",
    "Friedrichshain-Kreuzberg",
    "Pankow",
    "Charlottenburg-Wilmersdorf",
    "Spandau",
    "Steglitz-Zehlendorf",
    "Tempelhof-Schöneberg",
    "Neukölln",
    "Treptow-Köpenick",
    "Marzahn-Hellersdorf",
    "Lichtenberg",
    "Reinickendorf",
]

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
            "oepnv_haltestellen": 0.25,
            "einzelhandel": 0.20,
            "nachtleben": 0.15,
            "schulen_unis": 0.10,
            "buero_arbeitsplaetze": 0.10,
            "wohn_anteil": 0.10,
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
    """District boundary polygon from OSM (Nominatim)."""
    return ox.geocode_to_gdf(f"{name}, Berlin, Germany")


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
    pois = ox.features_from_polygon(district.geometry.union_all(), merged_tags())
    print(f"  {len(pois)} OSM objects", flush=True)

    count_features(hexes, pois)
    area_features(hexes, pois)
    autobahn_distance(hexes)
    for key, prof in PROFILE.items():
        hexes[f"score_{key}"] = placeholder_score(hexes, prof["weights"])
    hexes["bezirk"] = bezirk

    out = OUT_DIR / slugify(bezirk)
    out.mkdir(parents=True, exist_ok=True)
    hexes.to_file(out / "hexagone.geojson", driver="GeoJSON")
    hexes.drop(columns="geometry").to_csv(out / "features.csv", index=False)
    print(f"  -> {out}", flush=True)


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
    args = parser.parse_args()

    ox.settings.use_cache = True  # cache OSM responses in ./cache
    ox.settings.requests_timeout = 600
    for b in BEZIRKE if args.all else [args.bezirk]:
        try:
            process(b)
        except Exception as e:  # keep going so one failing district doesn't stop --all
            print(f"  !! {b} failed: {e}", flush=True)
        write_index()


if __name__ == "__main__":
    main()
