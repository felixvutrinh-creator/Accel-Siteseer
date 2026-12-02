"""Export the geodata behind standorte.py as files you can open in QGIS (or geojson.io) to explore.

Usage: python geo/export_ueberblick.py
Output: geo/daten/ueberblick/ (gitignored, all files GeoJSON in WGS84 / EPSG:4326) + LIESMICH.md
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import geopandas as gpd
import osmnx as ox
import pandas as pd
from shapely.geometry import box

import standorte as s

OUT = s.DATA_DIR / "ueberblick"
BEISPIEL_BEZIRK = "Neukölln"  # OSM details are exported for one district only (file size)


def save(gdf: gpd.GeoDataFrame, name: str) -> None:
    gdf.to_crs("EPSG:4326").to_file(OUT / name, driver="GeoJSON")
    print(f"  {name}: {len(gdf)} objects")


def bezirke() -> None:
    rows = []
    for name, rel in s.BEZIRKE.items():
        g = ox.geocode_to_gdf(f"R{rel}", by_osmid=True)
        rows.append({"bezirk": name, "osm_relation": rel, "geometry": g.geometry.iloc[0]})
    gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326")
    gdf["flaeche_km2"] = (gdf.to_crs(s.METRIC_CRS).area / 1e6).round(1)
    save(gdf, "01_bezirke.geojson")


def hexagone() -> None:
    files = sorted(s.OUT_DIR.glob("*/hexagone.geojson"))
    gdf = pd.concat([gpd.read_file(f) for f in files], ignore_index=True)
    save(gpd.GeoDataFrame(gdf, crs="EPSG:4326"), "02_hexagone_mit_scores.geojson")


def vbb() -> None:
    st = s.vbb_stops()
    gdf = gpd.GeoDataFrame(st[["stop_id", "station"]],
                           geometry=gpd.points_from_xy(st["stop_lon"], st["stop_lat"]), crs="EPSG:4326")
    save(gdf, "03_vbb_haltestellen_masten.geojson")


def zensus() -> None:
    """100 m cells as squares (EPSG:3035 cell centre +/- 50 m), Berlin only."""
    berlin = gpd.GeoSeries([box(*s.BERLIN_BBOX)], crs="EPSG:4326").to_crs("EPSG:3035").total_bounds
    with zipfile.ZipFile(s.ZENSUS_ZIP) as z, z.open("Zensus2022_Bevoelkerungszahl_100m-Gitter.csv") as f:
        g = pd.read_csv(f, sep=";", usecols=["x_mp_100m", "y_mp_100m", "Einwohner"])
    g = g[g["x_mp_100m"].between(berlin[0], berlin[2]) & g["y_mp_100m"].between(berlin[1], berlin[3])]
    g["einwohner"] = pd.to_numeric(g["Einwohner"], errors="coerce").fillna(0).astype(int)
    geom = [box(x - 50, y - 50, x + 50, y + 50) for x, y in zip(g["x_mp_100m"], g["y_mp_100m"])]
    save(gpd.GeoDataFrame(g[["einwohner"]], geometry=geom, crs="EPSG:3035"), "04_zensus2022_einwohner_100m.geojson")


def autobahn() -> None:
    save(s.motorway_junctions(), "05_autobahn_anschluesse.geojson")


def osm_beispiel() -> None:
    """OSM objects used for the counts and land-use shares, labelled with the feature they feed."""
    district = s.get_district(BEISPIEL_BEZIRK)
    pois = s.osm_features(district)
    pois["name"] = pois.get("name")
    slug = s.slugify(BEISPIEL_BEZIRK)

    pts = []
    for feat, tags in s.COUNT_TAGS.items():
        sel = pois[s.matches(pois, tags)][["name", "geometry"]].copy()
        sel["geometry"] = sel.geometry.to_crs(s.METRIC_CRS).centroid.to_crs("EPSG:4326")
        sel["feature"] = feat
        pts.append(sel)
    save(gpd.GeoDataFrame(pd.concat(pts).reset_index(drop=True), crs="EPSG:4326"), f"06_osm_punkte_{slug}.geojson")

    areas = []
    for feat, tags in s.AREA_TAGS.items():
        sel = pois[s.matches(pois, tags) & pois.geom_type.isin(["Polygon", "MultiPolygon"])][["landuse", "geometry"]].copy()
        sel["feature"] = feat
        areas.append(sel)
    save(gpd.GeoDataFrame(pd.concat(areas).reset_index(drop=True), crs="EPSG:4326"), f"07_osm_flaechennutzung_{slug}.geojson")


LIESMICH = """# Geodaten-Überblick (Siteseer, Geo-Teil)

Alle Dateien: GeoJSON, Koordinatensystem WGS84 (EPSG:4326). Öffnen am besten in **QGIS**
(Datei per Drag & Drop ins Kartenfenster ziehen) oder kleinere Dateien auf https://geojson.io.
Erzeugt mit `python geo/export_ueberblick.py`. Quellen und Lizenzen: `data/SOURCES.md`.

| Datei | Inhalt | Wichtige Spalten | Quelle |
|---|---|---|---|
| 01_bezirke | 12 Berliner Bezirke (admin_level 9) | `bezirk`, `osm_relation`, `flaeche_km2` | OpenStreetMap |
| 02_hexagone_mit_scores | H3-Hexagone (Auflösung 9, ca. 0,1 km²) aller bisher erzeugten Bezirke mit allen Features | alle Features, `score_doener`, `score_lager` (0-100, Platzhalter, relativ je Bezirk) | abgeleitet |
| 03_vbb_haltestellen_masten | Jeder Einstiegspunkt (Mast/Bahnsteig) im VBB, Raum Berlin | `stop_id`, `station` (Masten mit gleicher `station` = eine Haltestelle) | VBB GTFS |
| 04_zensus2022_einwohner_100m | 100-m-Gitterzellen mit Einwohnern, Raum Berlin | `einwohner` | Zensus 2022 (Destatis) |
| 05_autobahn_anschluesse | Autobahn-Anschlussstellen in und um Berlin | `ref`, `name` | OpenStreetMap |
| 06_osm_punkte_neukoelln | Alle OSM-Objekte, die in die Zählungen eingehen (Flächen als Mittelpunkt) | `feature` (welche Zählung), `name` | OpenStreetMap |
| 07_osm_flaechennutzung_neukoelln | Landnutzungs-Flächen für Gewerbe- und Wohnanteil | `feature`, `landuse` | OpenStreetMap |

Tipps für QGIS:
- 02 nach `score_doener` oder `score_lager` einfärben: Layer-Eigenschaften > Symbolisierung > Abgestuft.
- 04 über 02 legen und vergleichen, ob die Einwohnersumme pro Hexagon plausibel ist.
- 06 nach `feature` kategorisiert einfärben, um zu sehen, was z. B. als Konkurrenz gezählt wird.
- Hintergrundkarte: Browser-Fenster > XYZ Tiles > OpenStreetMap.

Hinweis: Zensus-Werte sind aus Datenschutzgründen leicht verändert (Geheimhaltung), Zellen ohne Einwohner fehlen.
"""


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ox.settings.use_cache = True
    for step in (bezirke, hexagone, vbb, zensus, autobahn, osm_beispiel):
        step()
    (OUT / "LIESMICH.md").write_text(LIESMICH)
    print(f"-> {OUT}")


if __name__ == "__main__":
    main()
