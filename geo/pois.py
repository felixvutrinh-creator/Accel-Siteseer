"""Generic POI table: how many businesses/facilities of each OSM type lie in each hexagon.

Lets the agent count competitors or clusters for ANY kind of business ("hairdresser", "pharmacy",
"bike workshop", ...) without us knowing the business type in advance.

Usage:
    python geo/pois.py "Neukölln"
    python geo/pois.py --all [--missing]

Output:
    geo/output/<slug>/pois.csv     long table: h3, kategorie (OSM "key=value", e.g. shop=hairdresser), anzahl
    geo/output/poi_kategorien.csv  every kategorie with its count across all generated districts
"""

from __future__ import annotations

import argparse

import geopandas as gpd
import h3
import osmnx as ox
import pandas as pd

import standorte as s

# OSM keys that describe businesses and facilities. An object can carry several (e.g. shop=bakery + amenity=cafe);
# it is then counted once per category.
KEYS = ["shop", "amenity", "craft", "healthcare", "office", "leisure", "tourism"]

# Street furniture and similar values that are no business and would only add noise.
SKIP = {
    "amenity": {"bench", "waste_basket", "bicycle_parking", "parking", "parking_space", "parking_entrance",
                "recycling", "post_box", "telephone", "drinking_water", "toilets", "shelter", "clock",
                "fountain", "waste_disposal", "hunting_stand", "grit_bin", "loading_dock", "letter_box",
                "water_point", "bbq", "lounger", "smoking_area", "give_box", "public_bookcase",
                "motorcycle_parking", "vending_machine", "table", "dog_toilet", "watering_place", "trolley_bay"},
    "leisure": {"park", "playground", "pitch", "garden", "picnic_table", "nature_reserve", "swimming_area",
                "track", "common", "dog_park", "slipway", "outdoor_seating", "firepit", "bleachers",
                "playground", "fitness_station", "bandstand", "bird_hide", "schoolyard", "recreation_ground"},
    "tourism": {"information", "viewpoint", "picnic_site", "artwork", "attraction"},
}


def district_pois(bezirk: str) -> pd.DataFrame:
    """Count OSM objects per hexagon and category for one district."""
    district = s.get_district(bezirk)
    poly = district.geometry.union_all()
    hex_ids = set(s.build_hexagons(district)["h3"])

    print(f"== {bezirk}: downloading OSM POIs ...", flush=True)
    pois = ox.features_from_bbox(tuple(poly.bounds), {k: True for k in KEYS})
    pois = pois[pois.intersects(poly)]
    centroids = pois.geometry.to_crs(s.METRIC_CRS).centroid.to_crs("EPSG:4326")
    cells = pd.Series([h3.latlng_to_cell(p.y, p.x, s.H3_RES) for p in centroids], index=pois.index)

    parts = []
    for key in KEYS:
        if key not in pois.columns:
            continue
        vals = pois[key].dropna()
        vals = vals[~vals.isin(SKIP.get(key, set()))]
        parts.append(pd.DataFrame({"h3": cells[vals.index], "kategorie": key + "=" + vals.astype(str)}))
    long = pd.concat(parts)
    long = long[long["h3"].isin(hex_ids)]
    table = long.groupby(["h3", "kategorie"]).size().rename("anzahl").reset_index()
    print(f"  {len(pois)} OSM objects -> {table['kategorie'].nunique()} categories, "
          f"{table['anzahl'].sum()} counted", flush=True)
    return table


def write_catalog() -> None:
    """All categories with their total count, so the agent can map 'Friseur' -> shop=hairdresser."""
    files = sorted(s.OUT_DIR.glob("*/pois.csv"))
    allp = pd.concat([pd.read_csv(f) for f in files])
    cat = allp.groupby("kategorie")["anzahl"].sum().sort_values(ascending=False).rename("anzahl_gesamt")
    cat.reset_index().to_csv(s.OUT_DIR / "poi_kategorien.csv", index=False)
    print(f"poi_kategorien.csv: {len(cat)} categories from {len(files)} districts")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("bezirk", nargs="?", default="Neukölln")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--missing", action="store_true", help="with --all: skip districts that have pois.csv")
    args = parser.parse_args()

    ox.settings.use_cache = True
    ox.settings.requests_timeout = 600
    for b in s.BEZIRKE if args.all else [args.bezirk]:
        out = s.OUT_DIR / s.slugify(b) / "pois.csv"
        if args.missing and out.exists():
            continue
        try:
            table = district_pois(b)
            out.parent.mkdir(parents=True, exist_ok=True)
            table.to_csv(out, index=False)
        except Exception as e:  # keep going so one failing district doesn't stop --all
            print(f"  !! {b} failed: {e}", flush=True)
    write_catalog()


if __name__ == "__main__":
    main()
