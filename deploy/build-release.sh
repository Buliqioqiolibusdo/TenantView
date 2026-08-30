#!/bin/bash
# Pack the already-installed Hermes *source* (no venv) and bake it into
# tenantview:latest. Does not dump ~/.hermes as the Docker context.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
CACHE="${ROOT}/deploy/.cache"
TAR="${CACHE}/hermes-src.tar.gz"
SRC="${HERMES_SRC:-$HOME/.hermes/hermes-agent}"

if [ ! -d "$SRC" ]; then
  echo "tenantview: Hermes source not found at $SRC" >&2
  echo "Install Hermes 0.20.6 on the build machine, or set HERMES_SRC." >&2
  exit 2
fi
mkdir -p "$CACHE"
echo "==> packing Hermes source from $SRC (no .venv)"
tar -C "$(dirname "$SRC")" \
  --exclude 'hermes-agent/.venv' \
  --exclude 'hermes-agent/venv' \
  --exclude 'hermes-agent/node_modules' \
  --exclude 'hermes-agent/.playwright' \
  --exclude 'hermes-agent/.git' \
  --exclude '__pycache__' \
  -czf "$TAR" "$(basename "$SRC")"

echo "==> docker build --target release (host network for PyPI/uv)"
docker build --network=host -f deploy/Dockerfile --target release -t tenantview:latest .

echo "==> hermes binary in image"
docker run --rm --entrypoint python3 \
  -e TENANTVIEW_HERMES_HOME=/opt/hermes \
  -e PYTHONPATH=/opt/tenantview \
  tenantview:latest -c \
  'from tenantview.hermes_wrap import hermes_binary; p=hermes_binary(); assert p and p.is_file(), p; print(p)'
