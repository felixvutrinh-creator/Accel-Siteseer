#!/bin/sh
# Run geo/qgis_projekt.py with the Python that ships inside QGIS.app (macOS).
R=/Applications/QGIS.app/Contents/Resources
PYTHONHOME=$R PYTHONPATH=$R/python3.11:$R/python3.11/site-packages:$R/python3.11/lib-dynload \
  QT_QPA_PLATFORM=offscreen /Applications/QGIS.app/Contents/MacOS/python3.12 "$(dirname "$0")/qgis_projekt.py"
