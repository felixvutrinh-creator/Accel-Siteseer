# Data sources

Every dataset used by the app, with its source, licence and date. Shown in the UI and the submission.

| Dataset | Source (URL) | Licence | Download date | Used for |
|---|---|---|---|---|
| _e.g. Land use / commercial areas_ | _Berlin Geoportal_ | _dl-de/by-2-0_ | _2026-12-02_ | _area candidates_ |
| OpenStreetMap (district boundaries, POIs, land use, Autobahn junctions) | https://www.openstreetmap.org via Overpass/Nominatim (OSMnx) | ODbL 1.0 | 2026-12-02 | geo/standorte.py: counts, land-use shares, Autobahn distance |
| VBB GTFS timetable, "mastscharf" (stops.txt) | https://unternehmen.vbb.de/fileadmin/user_upload/VBB/Dokumente/API-Datensaetze/gtfs-mastscharf/GTFS.zip | CC BY 4.0 (to verify on the VBB open-data page) | 2026-12-02 | geo/standorte.py: `vbb_haltestellen` (distinct stops per hexagon) |
| Zensus 2022, population in 100 m grid | https://www.destatis.de/static/DE/zensus/gitterdaten/Zensus2022_Bevoelkerungszahl.zip | dl-de/by-2-0 (to verify) | 2026-12-02 | geo/standorte.py: `einwohner` (residents per hexagon) |
