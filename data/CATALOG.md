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

### Feature descriptions for `tools.py` FEATURES (new columns, 2 Dec 2026)
Suggested lines for the model-facing catalog (Felix to paste; the "as of" date belongs in the description):

```python
"einwohner_1km": "Residents within ~1 km of the hexagon centre (hexagon + 3 H3 rings, city-wide), Zensus 2022 (as of 15 May 2022), persons; catchment size",
"anteil_unter18": "Share of residents under 18 in the hexagon, Zensus 2022 (as of 15 May 2022), 0-1; families with children. Missing where suppressed for privacy",
"anteil_18_29": "Share of residents aged 18-29, Zensus 2022 (as of 15 May 2022), 0-1; students and young adults. Missing where suppressed",
"anteil_ab65": "Share of residents aged 65+, Zensus 2022 (as of 15 May 2022), 0-1; seniors. Missing where suppressed",
"bodenrichtwert": "Area-weighted land value of the hexagon, EUR/m2, Bodenrichtwerte Berlin as of 1 Jan 2026; proxy for cost level of the area (NOT a rent). Missing on water/railway land",
```

Notes for scoring:
- `bodenrichtwert` is very skewed (median ~500, max ~13,800 EUR/m2). With min-max normalisation a few city-centre
  hexagons squash all others to ~0; rank or log normalisation works better for this column.
- Age shares are missing (NaN) in ~15 % of populated hexagons; treat NaN as "no data", not as 0.
- Suggested DATA_GAPS line: "Population and age data are from Zensus 2022 (as of 15 May 2022); new-build areas since then are underestimated."

### More columns (2 Dec 2026, afternoon)
All count features are now computed city-wide (objects near district borders counted once, in the right hexagon)
and have a `*_600m` variant (hexagon + 2 H3 rings). `restaurants` = restaurants and cafés only.

| Column | Meaning | Unit | Source, as of |
|---|---|---|---|
| `<count>_600m` | same count within ~600 m | count | OSM live / VBB 2026-12-01 |
| `gewerbe_amtlich_anteil` | share of hexagon in land-value zones with predominant use commercial/industrial | 0-1 | Bodenrichtwerte 2026-01-01 |
| `kern_misch_anteil` | share in core (M1) or mixed-use (M2) zones | 0-1 | Bodenrichtwerte 2026-01-01 |
| `lagerflaeche_m2`, `lagerflaeche_600m_m2` | footprint of OSM buildings tagged warehouse/industrial | m2 | OSM live |
| `groesste_halle_600m_m2` | largest such building within ~600 m | m2 | OSM live |

Known gaps: many industrial buildings in OSM are tagged only `building=yes` and are missed; footprints are
ground area, not usable floor space; existing buildings say nothing about vacancy. The land-value zone use is the
predominant use of the zone, not the legally binding zoning (Bebauungsplan).

| `oepnv_abfahrten_h`, `oepnv_abfahrten_600m_h` | departures per hour, weekday (Wed 2026-12-09) 06-22h, stops with pickup | count/h | VBB GTFS stop_times, export 2026-12-01 |
| `anteil_unter18_600m`, `anteil_18_29_600m`, `anteil_ab65_600m` | age shares within ~600 m (>= 50 residents) | 0-1 | Zensus 2022 (2022-05-15) |

Age data coverage: per hexagon 51 % (33 % of hexagons have no residents, 9 % fewer than 50, the rest are suppressed
100 m cells), within 600 m 99 % of populated hexagons. Prefer the `_600m` age shares.

### Location factor catalog: `src/config.py`
All 36 classic location factors (22 hard, 14 soft) with status `abgedeckt` (8), `teilweise` (12), `berlinweit` (8,
same everywhere in Berlin, not scored) or `luecke` (8, no open data), the features that measure them and a note.
`tools.score_areas` returns `location_factors` for every run: which factors the chosen criteria cover, which are
Berlin-wide and which are data gaps. New features from `pois.csv`: `kitas_600m`, `gesundheit_600m`, `hochschulen_600m`.
