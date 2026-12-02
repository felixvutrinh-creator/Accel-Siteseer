# Data sources

Every dataset used by the app, with its source, licence and date. Shown in the UI and the submission.

**Live service (fetched per request, not stored):** Digitale farbige TrueOrthophotos 2024 (DOP20RGBI), aerial photos
at 20 cm resolution, Geoportal Berlin WMS `https://gdi.berlin.de/services/wms/truedop_2024`, layer `truedop_2024`,
licence Datenlizenz Deutschland Zero 2.0 (dl-de/zero-2-0), no access restrictions. Used by `inspect_site_imagery`.

| Dataset | Source (URL) | Licence | Download date | Data as of | Used for |
|---|---|---|---|---|---|
| _e.g. Land use / commercial areas_ | _Berlin Geoportal_ | _dl-de/by-2-0_ | _2026-12-02_ | _-_ | _area candidates_ |
| OpenStreetMap (district boundaries, POIs, land use, Autobahn junctions) | https://www.openstreetmap.org via Overpass/Nominatim (OSMnx) | ODbL 1.0 | 2026-12-02 | live (2026-12-02) | geo/standorte.py: counts, land-use shares, Autobahn distance |
| VBB GTFS timetable, "mastscharf" (stops.txt) | https://unternehmen.vbb.de/fileadmin/user_upload/VBB/Dokumente/API-Datensaetze/gtfs-mastscharf/GTFS.zip | CC BY 4.0 (to verify on the VBB open-data page) | 2026-12-02 | timetable export 2026-12-01 | geo/standorte.py: `vbb_haltestellen` (stops.txt), `oepnv_abfahrten_*` (stop_times, calendar, trips; reference day Wed 2026-12-09) |
| Zensus 2022, population in 100 m grid | https://www.destatis.de/static/DE/zensus/gitterdaten/Zensus2022_Bevoelkerungszahl.zip | dl-de/by-2-0 (to verify) | 2026-12-02 | **reference date 2022-05-15** (published 2024) | geo/standorte.py: `einwohner`, `einwohner_1km` (residents per hexagon) |
| Zensus 2022, age in 5 classes, 100 m grid | https://www.destatis.de/static/DE/zensus/gitterdaten/Alter_in_5_Altersklassen.zip | dl-de/by-2-0 (to verify) | 2026-12-02 | **reference date 2022-05-15** | geo/standorte.py: `anteil_unter18`, `anteil_18_29`, `anteil_ab65` |
| Bodenrichtwerte (land values), Gutachterausschuss für Grundstückswerte Berlin | WFS https://gdi.berlin.de/services/wfs/brw2026 (layer brw2026:brw2026_vector) | dl-de/zero-2-0 (stated in the WFS capabilities) | 2026-12-02 | **2026-01-01** | geo/standorte.py: `bodenrichtwert` |
| Verkehrsmengen DTVw 2023 (Kfz, Rad), Senatsverwaltung Berlin | WFS https://gdi.berlin.de/services/wfs/verkehrsmengen_2023 (layers dtvw2023kfz, dtvw2023rad) | dl-de/zero-2-0 (stated in the WFS capabilities) | 2026-12-02 | **2023** | geo/standorte.py: `verkehr_kfz_tag`, `verkehr_rad_tag` |
| OpenStreetMap parking (amenity=parking, Berlin bbox) | Overpass via OSMnx, one query | ODbL 1.0 | 2026-12-02 | live (2026-12-02) | geo/standorte.py: `parkplaetze_600m`, `parkflaeche_600m_m2` |
