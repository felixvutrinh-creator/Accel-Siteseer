# Data catalog

One entry per dataset, filled in by the domain expert. Files in `data/raw/` are never edited by hand;
`data/prepare.py` turns them into compact files in `data/processed/`.

## Template (copy for each dataset)

### <Dataset name>
- **Source URL:**
- **Licence:**
- **Download date:**
- **Area covered:**
- **Coordinate system (CRS):** e.g. EPSG:25833
- **File name in data/raw/:**
- **Relevant columns:**

| Column | Meaning | Unit |
|---|---|---|
| | | |

- **Notes / known gaps:**

## Geo outputs (Geo2 branch, produced by geo/standorte.py and geo/pois.py)

### Hexagon features: `geo/output/<district>/features.csv`
- **Source:** OpenStreetMap, VBB GTFS, Zensus 2022 (see `data/SOURCES.md`)
- **Area covered:** one file per Berlin district (12), H3 resolution 9 (~0.1 km2 per hexagon)
- **CRS:** none in the CSV (keyed by `h3`); `hexagone.geojson` next to it has the polygons in EPSG:4326
- **Columns:** `h3`, `bezirk`, feature columns as described in `tools.py` `FEATURES`;
  `score_doener` / `score_lager` are placeholder demo scores for the geo preview map, not for the agent.

### Generic POI counts: `geo/output/<district>/pois.csv`
Counts of businesses and facilities of every OSM type per hexagon, so competitors or clusters can be counted
for any business the user describes (not only fast food).
- **Source:** OpenStreetMap (keys shop, amenity, craft, healthcare, office, leisure, tourism; street furniture
  such as benches or parking removed), downloaded 2026-12-02, ODbL
- **Format:** long table, only rows with anzahl > 0

| Column | Meaning | Unit |
|---|---|---|
| h3 | H3 cell id (res 9), joins to `features.csv` | - |
| kategorie | OSM tag as `key=value`, e.g. `shop=hairdresser`, `amenity=pharmacy`, `craft=carpenter` | - |
| anzahl | objects with this tag in the hexagon (an object with two tags counts in both) | count |

- **Lookup list:** `geo/output/poi_kategorien.csv` lists every `kategorie` with `anzahl_gesamt` across Berlin,
  so the model can map a free-text business ("Friseur") to OSM tags (`shop=hairdresser`) and check it exists.
- **Known gaps:** OSM completeness varies by area; counts are proxies, not verified business registers.
