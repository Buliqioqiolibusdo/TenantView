#!/bin/bash
# Build the runtime image (no Hermes) and prove nested unshare Warden still isolates.
# This kernel needs privileged for unshare --mount-proc (SYS_ADMIN alone is not enough).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
MODE_FILE="${ROOT}/deploy/.last-jail-mode"

echo "==> building tenantview:runtime"
docker build -f deploy/Dockerfile --target runtime -t tenantview:runtime .

UID_GID="$(id -u):$(id -g)"

run_probe() {
  docker run --rm "$@" \
    --user "${UID_GID}" \
    -v "${ROOT}/data:/data:rw" \
    -e TENANTVIEW_DATA=/data \
    tenantview:runtime probe
}

echo "==> probe with SYS_ADMIN (expected to fail on this kernel if mount-proc is blocked)"
if run_probe \
  --cap-add SYS_ADMIN \
  --cap-add NET_ADMIN \
  --security-opt seccomp=unconfined \
  --security-opt apparmor=unconfined \
  --device /dev/net/tun
then
  echo sys_admin >"$MODE_FILE"
  echo "PASS  nested Warden works with SYS_ADMIN"
  exit 0
fi

echo "==> retrying privileged (one container for all employees, not one container per user)"
if run_probe --privileged --device /dev/net/tun; then
  echo privileged >"$MODE_FILE"
  echo "PASS  nested Warden works with privileged=true"
  exit 0
fi

echo "FAIL  nested unshare did not run in Docker. Do not silently switch to one-container-per-user." >&2
exit 1
