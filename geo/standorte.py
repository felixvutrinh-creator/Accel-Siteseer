"""Build an H3 hexagon grid with OpenStreetMap features for one Berlin district.

Usage:
    python geo/standorte.py "Friedrichshain-Kreuzberg"
    python geo/standorte.py --all          # every district (slow, many OSM queries)

Output per district in geo/output/<slug>/:
    hexagone.geojson  hexagons (WGS84) with features + placeholder score (for the Leaflet map)
    features.csv      same features without geometry (input for the model)
Plus geo/output/bezirke.json listing the districts that have been generated (for the dropdown).
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import geopandas as gpd
import h3
import osmnx as ox
import pandas as pd
from shapely.geometry import Polygon

H3_RES = 9  # ~0.1 km2 per hexagon, roughly a few street blocks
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

# Feature name -> OSM tags. Counted per hexagon.
FEATURE_TAGS: dict[str, dict] = {
    "konkurrenz_imbiss": {"amenity": "fast_food"},  # direct competitors
    "restaurants": {"amenity": ["restaurant", "cafe", "bar", "pub"]},
    "oepnv_haltestellen": {"public_transport": "platform", "railway": ["station", "halt"]},
    "schulen_unis": {"amenity": ["school", "university", "college"]},
    "einzelhandel": {"shop": True},
    "buero_arbeitsplaetze": {"office": True},
    "nachtleben": {"amenity": ["nightclub", "bar", "pub"]},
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
    cells = h3.geo_to_cells(geom, H3_RES)
    rows = []
    for c in cells:
        # h3 returns (lat, lng); shapely needs (lng, lat)
        boundary = [(lng, lat) for lat, lng in h3.cell_to_boundary(c)]
        rows.append({"h3": c, "geometry": Polygon(boundary)})
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def merged_tags() -> dict:
    """Union of all FEATURE_TAGS, so OSM is queried once instead of once per feature."""
    merged: dict = {}
    for tags in FEATURE_TAGS.values():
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


def count_features(hexes: gpd.GeoDataFrame, district: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Download OSM features for the district once and count each category per hexagon."""
    polygon = district.geometry.union_all()
    print("  downloading OSM features (one Overpass query) ...", flush=True)
    pois = ox.features_from_polygon(polygon, merged_tags())
    print(f"  {len(pois)} OSM objects", flush=True)

    # Polygons (e.g. buildings tagged as shops) -> centroid computed in a metric CRS
    centroids = pois.geometry.to_crs("EPSG:25833").centroid.to_crs("EPSG:4326")
    pois = pois.assign(h3=[h3.latlng_to_cell(p.y, p.x, H3_RES) for p in centroids])

    for name, tags in FEATURE_TAGS.items():
        sel = pois[matches(pois, tags)]
        counts = sel.groupby("h3").size()
        hexes[name] = hexes["h3"].map(counts).fillna(0).astype(int)
        print(f"  {name}: {len(sel)}")
    return hexes


def placeholder_score(hexes: gpd.GeoDataFrame) -> pd.Series:
    """Simple 0-100 score so the map has something to show. The model replaces this later."""
    def norm(col: str) -> pd.Series:
        m = hexes[col].max()
        return hexes[col] / m if m > 0 else hexes[col] * 0.0

    raw = (
        0.30 * norm("oepnv_haltestellen")
        + 0.25 * norm("einzelhandel")
        + 0.15 * norm("schulen_unis")
        + 0.15 * norm("buero_arbeitsplaetze")
        + 0.15 * norm("nachtleben")
        - 0.20 * norm("konkurrenz_imbiss")
    )
    span = raw.max() - raw.min()
    return ((raw - raw.min()) / span * 100).round(1) if span > 0 else raw * 0


def process(bezirk: str) -> None:
    print(f"== {bezirk}")
    district = get_district(bezirk)
    hexes = build_hexagons(district)
    print(f"  {len(hexes)} hexagons (res {H3_RES})")
    hexes = count_features(hexes, district)
    hexes["score"] = placeholder_score(hexes)
    hexes["bezirk"] = bezirk

    out = OUT_DIR / slugify(bezirk)
    out.mkdir(parents=True, exist_ok=True)
    hexes.to_file(out / "hexagone.geojson", driver="GeoJSON")
    hexes.drop(columns="geometry").to_csv(out / "features.csv", index=False)
    print(f"  -> {out}")


def write_index() -> None:
    """List of generated districts, read by index.html for the dropdown."""
    done = [{"name": b, "slug": slugify(b)} for b in BEZIRKE
            if (OUT_DIR / slugify(b) / "hexagone.geojson").exists()]
    (OUT_DIR / "bezirke.json").write_text(json.dumps(done, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("bezirk", nargs="?", default="Friedrichshain-Kreuzberg")
    parser.add_argument("--all", action="store_true", help="process all 12 districts")
    args = parser.parse_args()

    ox.settings.use_cache = True  # cache OSM responses in ./cache
    ox.settings.log_console = False
    for b in BEZIRKE if args.all else [args.bezirk]:
        process(b)
    write_index()


if __name__ == "__main__":
    main()
