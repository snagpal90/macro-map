#!/usr/bin/env bash
# Builds web/public/tiles/boundaries.pmtiles (states, metros, counties) from Census cartographic boundary files.
# Needs tippecanoe (felt/tippecanoe) on PATH; the web workflow builds it.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
python "$ROOT/web/scripts/boundaries_geojson.py" "$WORK"
mkdir -p "$ROOT/web/public/tiles"
tippecanoe -o "$ROOT/web/public/tiles/boundaries.pmtiles" --force \
  -Z0 -z10 --detect-shared-borders --no-tile-size-limit --no-feature-limit \
  --simplification=6 \
  -L state:"$WORK/state.geojsonl" -L cbsa:"$WORK/cbsa.geojsonl" -L county:"$WORK/county.geojsonl" \
  --attribution='Boundaries: <a href="https://www.census.gov/geographies/mapping-files.html">US Census Bureau</a>'
ls -la "$ROOT/web/public/tiles"
