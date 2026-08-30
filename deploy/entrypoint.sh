#!/bin/sh
set -eu

export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="${PYTHONPATH:-/opt/tenantview}"
export TENANTVIEW_DATA="${TENANTVIEW_DATA:-/data}"
export TENANTVIEW_HERMES_HOME="${TENANTVIEW_HERMES_HOME:-/opt/hermes}"
HOST="${TENANTVIEW_HOST:-0.0.0.0}"
PORT="${TENANTVIEW_PORT:-8787}"
ENGINE="${TENANTVIEW_ENGINE:-hermes}"

if [ "$#" -gt 0 ]; then
  exec python3 -m tenantview "$@"
fi

if [ ! -d "${TENANTVIEW_DATA}/profile" ] || [ ! -d "${TENANTVIEW_DATA}/skills" ]; then
  echo "tenantview: ${TENANTVIEW_DATA} must contain profile/ and skills/ (bind-mount the host data dir)" >&2
  exit 2
fi

exec python3 -m tenantview serve --host "$HOST" --port "$PORT" --engine "$ENGINE"
