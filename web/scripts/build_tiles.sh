#!/usr/bin/env bash
# Builds web/public/tiles/boundaries.pmtiles (states, metros, counties, census tracts from zoom 8) from Census cartographic boundary files.
# Needs tippecanoe (felt/tippecanoe) on PATH; the web workflow builds it.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
python "$ROOT/web/scripts/boundaries_geojson.py" "$WORK"
mkdir -p "$ROOT/web/tiles-build"
tippecanoe -o "$ROOT/web/tiles-build/boundaries.pmtiles" --force \
  -Z0 -z10 --detect-shared-borders --no-tile-size-limit --no-feature-limit \
  --simplification=6 \
  -L state:"$WORK/state.geojsonl" -L cbsa:"$WORK/cbsa.geojsonl" -L county:"$WORK/county.geojsonl" \
  -L tract:"$WORK/tract.geojsonl" \
  --attribution='Boundaries: <a href="https://www.census.gov/geographies/mapping-files.html">US Census Bureau</a>'
ls -la "$ROOT/web/tiles-build"

# Grid overlay: high-voltage lines and substations (skipped if the sources are unreachable)
GRID="$(mktemp -d)"
python "$ROOT/web/scripts/grid_geojson.py" "$GRID" || true
if [ -s "$GRID/lines.geojsonl" ] && [ -s "$GRID/subs.geojsonl" ]; then
  tippecanoe -o "$ROOT/web/tiles-build/grid.pmtiles" --force -Z3 -z11 \
    --drop-densest-as-needed --extend-zooms-if-still-dropping \
    -L lines:"$GRID/lines.geojsonl" -L subs:"$GRID/subs.geojsonl" \
    --attribution='Grid: HIFLD (DHS), via ORNL and NASA NCCS'
fi
ls -la "$ROOT/web/tiles-build"

# Freight overlay: Class I rail, intermodal ramps, principal ports, Part 139 airports (BTS NTAD; skipped if unreachable)
FR="$(mktemp -d)"
python "$ROOT/web/scripts/freight_geojson.py" "$FR" || true
python "$ROOT/web/scripts/faf_flows.py" "$FR" || true
LAYERS=()
for l in rail ramps ports airports flows; do [ -s "$FR/$l.geojsonl" ] && LAYERS+=(-L "$l:$FR/$l.geojsonl"); done
if [ ${#LAYERS[@]} -gt 0 ]; then
  tippecanoe -o "$ROOT/web/tiles-build/freight.pmtiles" --force -Z3 -z11 \
    --drop-densest-as-needed --extend-zooms-if-still-dropping "${LAYERS[@]}" \
    --attribution='Freight: BTS National Transportation Atlas Database; flows: BTS/FHWA Freight Analysis Framework'
fi
ls -la "$ROOT/web/tiles-build"

# Towers overlay: FCC-registered towers by owner (skipped if the FCC file is unreachable)
TW="$(mktemp -d)"
python "$ROOT/web/scripts/towers_geojson.py" "$TW" || true
if [ -s "$TW/towers.geojsonl" ]; then
  tippecanoe -o "$ROOT/web/tiles-build/towers.pmtiles" --force -Z3 -z12 \
    --drop-densest-as-needed --extend-zooms-if-still-dropping -L towers:"$TW/towers.geojsonl" \
    --attribution='Towers: FCC Antenna Structure Registration'
fi
ls -la "$ROOT/web/tiles-build"
