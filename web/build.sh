#!/usr/bin/env bash
# Build the static browser version of Flexure Designer into web/dist/.
#
#   web/build.sh            build web/dist/
#   web/build.sh --check    build, then run the headless check (web/check/)
#
# Needs uv and network access to PyPI (pinned wheels). The output is static
# files only; Pyodide itself loads from the jsDelivr CDN at the version below.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST="$ROOT/web/dist"
PYODIDE_VERSION="${PYODIDE_VERSION:-0.29.5}"  # Python 3.13, inside requires-python

rm -rf "$DIST"
mkdir -p "$DIST/wheels"

# The package wheel, built from src/ exactly as the desktop release.
uv build --wheel --project "$ROOT" -o "$DIST/wheels" >/dev/null

# Pure-Python dependencies that the Pyodide distribution lacks, pinned to uv.lock.
PINS=($(uv run --no-project --python 3.13 python "$ROOT/web/tools/pins.py" "$ROOT/uv.lock"))
uv run --no-project --python 3.13 --with pip python -m pip download --quiet --no-deps --only-binary=:all: \
  --python-version 3.13 --implementation py --abi none --platform any \
  -d "$DIST/wheels" "${PINS[@]}"

# page_policy.py, which gives each page its policy, imports fastapi.
FASTAPI="$(uv run --no-project --python 3.13 python "$ROOT/web/tools/pins.py" "$ROOT/uv.lock" fastapi)"
uv run --no-project --python 3.13 --with "$FASTAPI" python "$ROOT/web/tools/build_dist.py" \
  --root "$ROOT" --dist "$DIST" --pyodide "$PYODIDE_VERSION"

echo "web/dist: $(du -sh "$DIST" | cut -f1) ($(find "$DIST" -type f | wc -l | tr -d ' ') files)"

if [[ "${1:-}" == "--check" ]]; then
  node "$ROOT/web/check/smoke.mjs" "$DIST"
fi
