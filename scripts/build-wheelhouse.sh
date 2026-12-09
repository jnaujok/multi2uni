#!/usr/bin/env bash
# Build an offline wheelhouse: the multi2uni wheel plus its runtime
# dependencies (main group only, never the test or dev groups).
#
#   scripts/build-wheelhouse.sh [OUTDIR]     # default: ./wheelhouse
#
# On the airgapped host:
#   python3 -m venv /opt/multi2uni
#   /opt/multi2uni/bin/pip install --no-index --find-links OUTDIR multi2uni
set -euo pipefail

cd "$(dirname "$0")/.."
out="${1:-wheelhouse}"
rm -rf "$out" dist
mkdir -p "$out"

poetry build --format wheel
cp dist/*.whl "$out/"

# Runtime requirements from the lock file. The runtime is stdlib-only today,
# so this is usually empty, but it keeps working if dependencies are added.
poetry export --only main --without-hashes --format requirements.txt \
    --output "$out/requirements.txt"
if grep -qv '^\s*\(#\|$\)' "$out/requirements.txt"; then
    python3 -m pip wheel --wheel-dir "$out" -r "$out/requirements.txt"
fi

(cd "$out" && sha256sum ./*.whl > SHA256SUMS)
echo "Wheelhouse ready in $out/:"
ls -1 "$out"
