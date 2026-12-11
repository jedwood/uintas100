#!/bin/bash
# Offline regression suite for scripts/lidar/ (docs/lidar-plan.md): hillshade light
# direction, shore stats on a synthetic lake, DEM chunk stitching, coverage lookup.
# No network, no real data. The system pythons have no numpy, so uv supplies the deps.
#
#   tests/lidar/run.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
exec uv run --with numpy --with scipy --with pillow --with rasterio --with pyproj --with shapely python3 tests/lidar/test_lidar.py
