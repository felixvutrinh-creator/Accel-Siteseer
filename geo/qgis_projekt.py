"""Build a ready-styled QGIS project from the files in geo/daten/ueberblick/.

Runs with the Python bundled in QGIS (not the project venv), see geo/qgis_projekt.sh.
Output: geo/daten/ueberblick/siteseer_ueberblick.qgz (layer paths stored relative to the project).
"""

from pathlib import Path

from qgis.core import (
    QgsApplication, QgsClassificationEqualInterval, QgsCoordinateReferenceSystem, QgsGradientColorRamp,
    QgsGraduatedSymbolRenderer, QgsMarkerSymbol, QgsPalLayerSettings, QgsProject, QgsRasterLayer,
    QgsStyle, QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling, QgsFillSymbol,
)
from qgis.PyQt.QtGui import QColor, QFont

DIR = Path(__file__).parent / "daten" / "ueberblick"


def vector(project: QgsProject, file: str, name: str) -> QgsVectorLayer:
    layer = QgsVectorLayer(str(DIR / file), name, "ogr")
    if not layer.isValid():
        raise RuntimeError(f"Could not load {file}")
    project.addMapLayer(layer)
    return layer


def graduated(layer: QgsVectorLayer, field: str, ramp_name: str, classes: int, opacity: float) -> None:
    renderer = QgsGraduatedSymbolRenderer(field)
    renderer.setClassificationMethod(QgsClassificationEqualInterval())
    renderer.setSourceColorRamp(QgsStyle.defaultStyle().colorRamp(ramp_name))
    symbol = QgsFillSymbol.createSimple({"outline_style": "no"})
    renderer.setSourceSymbol(symbol)
    renderer.updateClasses(layer, classes)
    layer.setRenderer(renderer)
    layer.setOpacity(opacity)


def main() -> None:
    qgs = QgsApplication([], False)
    qgs.initQgis()
    project = QgsProject.instance()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    root = project.layerTreeRoot()

    # Added bottom to top; QGIS draws the last added layer on top.
    osm = QgsRasterLayer("type=xyz&url=https://tile.openstreetmap.org/{z}/{x}/{y}.png&zmax=19&zmin=0",
                         "OpenStreetMap (Hintergrund)", "wms")
    project.addMapLayer(osm)

    zensus = vector(project, "04_zensus2022_einwohner_100m.geojson", "Zensus 2022: Einwohner pro 100 m")
    graduated(zensus, "einwohner", "Blues", 6, 0.8)
    root.findLayer(zensus.id()).setItemVisibilityChecked(False)  # large; switch on when needed

    lager = vector(project, "02_hexagone_mit_scores.geojson", "Score Lagerhalle (Platzhalter)")
    graduated(lager, "score_lager", "Viridis", 5, 0.7)
    root.findLayer(lager.id()).setItemVisibilityChecked(False)

    doener = vector(project, "02_hexagone_mit_scores.geojson", "Score Dönerladen (Platzhalter)")
    graduated(doener, "score_doener", "Reds", 5, 0.7)

    vbb = vector(project, "03_vbb_haltestellen_masten.geojson", "VBB-Haltestellen (Masten)")
    vbb.setRenderer(vbb.renderer().__class__(QgsMarkerSymbol.createSimple(
        {"name": "circle", "size": "1.2", "color": "30,90,200", "outline_style": "no"})))
    root.findLayer(vbb.id()).setItemVisibilityChecked(False)

    bezirke = vector(project, "01_bezirke.geojson", "Bezirke")
    bezirke.setRenderer(bezirke.renderer().__class__(QgsFillSymbol.createSimple(
        {"style": "no", "outline_color": "40,40,40", "outline_width": "0.6"})))
    labels = QgsPalLayerSettings()
    labels.fieldName = "bezirk"
    fmt = QgsTextFormat()
    fmt.setFont(QFont("Helvetica", 10, QFont.Bold))
    fmt.setColor(QColor(30, 30, 30))
    fmt.buffer().setEnabled(True)
    labels.setFormat(fmt)
    bezirke.setLabeling(QgsVectorLayerSimpleLabeling(labels))
    bezirke.setLabelsEnabled(True)

    for name in ("05_autobahn_anschluesse.geojson", "06_osm_punkte_neukoelln.geojson",
                 "07_osm_flaechennutzung_neukoelln.geojson"):
        if (DIR / name).exists():  # optional layers, exported once Overpass is free
            layer = vector(project, name, name.removesuffix(".geojson")[3:].replace("_", " "))
            root.findLayer(layer.id()).setItemVisibilityChecked(False)

    out = DIR / "siteseer_ueberblick.qgz"
    project.write(str(out))
    print(f"-> {out}")
    qgs.exitQgis()


if __name__ == "__main__":
    main()
