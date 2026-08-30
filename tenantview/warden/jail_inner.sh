#!/bin/bash
# Args: <stage> <profile> <skills> [--] <cmd...>
# Env (Warden protocol): WARDEN_NETWORK=none|host|gateway
#      WARDEN_TMP_SIZE=64M
#      WARDEN_NET_ALLOW=ip:port  (gateway only)
#      WARDEN_PATH=...
set -euo pipefail

PATH="/usr/sbin:/sbin:/usr/bin:/bin:${PATH:-}"
export PATH

STAGE=$1
PROFILE=$2
SKILLS=$3
shift 3
if [[ "${1:-}" == "--" ]]; then
  shift
fi
if [[ "$#" -lt 1 ]]; then
  echo "warden: missing command" >&2
  exit 2
fi

TMP_SIZE="${WARDEN_TMP_SIZE:-${FSAGENT_TMP_SIZE:-64M}}"

mount --make-rprivate /
ROOT="$STAGE"
mkdir -p "$ROOT"/{usr,bin,lib,lib64,etc,dev,proc,tmp,profile,skills}

bind_ro() {
  local src=$1 dst=$2
  if [[ -d "$src" ]]; then
    mkdir -p "$dst"
    mount --bind "$src" "$dst"
    mount -o remount,bind,ro "$dst"
  elif [[ -f "$src" ]]; then
    mkdir -p "$(dirname "$dst")"
    touch "$dst"
    mount --bind "$src" "$dst"
    mount -o remount,bind,ro "$dst"
  fi
}

for d in usr bin lib lib64; do
  bind_ro "/$d" "$ROOT/$d"
done

for f in passwd group nsswitch.conf hosts ld.so.cache os-release localtime resolv.conf; do
  bind_ro "/etc/$f" "$ROOT/etc/$f"
done
bind_ro /etc/ssl "$ROOT/etc/ssl"
bind_ro /etc/ca-certificates "$ROOT/etc/ca-certificates"
bind_ro /etc/ssl/certs "$ROOT/etc/ssl/certs"

mkdir -p "$ROOT/profile" "$ROOT/skills"
mount --bind "$PROFILE" "$ROOT/profile"

# Bind each company skill directory. Do not mount the whole company tree:
# that would leak a host-side skills/dept/ folder to every employee.
mount -t tmpfs -o mode=0755 tmpfs "$ROOT/skills"
if [[ -d "$SKILLS" ]]; then
  for skill in "$SKILLS"/*; do
    [[ -e "$skill" ]] || continue
    name=$(basename "$skill")
    [[ "$name" == "dept" ]] && continue
    bind_ro "$skill" "$ROOT/skills/$name"
  done
fi

if [[ -f "$STAGE/.ro-binds" ]]; then
  while IFS='|' read -r src dst; do
    [[ -z "${src:-}" || -z "${dst:-}" ]] && continue
    bind_ro "$src" "$ROOT$dst"
  done < "$STAGE/.ro-binds"
fi

mount -t tmpfs -o "size=${TMP_SIZE},mode=1777" tmpfs "$ROOT/tmp"
mount -t proc proc "$ROOT/proc"

for n in null zero urandom random tty; do
  if [[ -e "/dev/$n" ]]; then
    touch "$ROOT/dev/$n"
    mount --bind "/dev/$n" "$ROOT/dev/$n"
  fi
done
ln -sfn /proc/self/fd "$ROOT/dev/fd"
ln -sfn /proc/self/fd/0 "$ROOT/dev/stdin"
ln -sfn /proc/self/fd/1 "$ROOT/dev/stdout"
ln -sfn /proc/self/fd/2 "$ROOT/dev/stderr"

NETWORK="${WARDEN_NETWORK:-${FSAGENT_NETWORK:-}}"
if [[ "$NETWORK" == "gateway" ]]; then
  ip link set lo up
  for _i in $(seq 1 100); do
    [[ -f "$STAGE/.net-ready" ]] && break
    sleep 0.1
  done
  if [[ ! -f "$STAGE/.net-ready" ]]; then
    echo "warden: slirp4netns not ready" >&2
    exit 2
  fi
  ALLOW="${WARDEN_NET_ALLOW:-${FSAGENT_NET_ALLOW:-}}"
  if [[ ! "$ALLOW" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+:[0-9]+$ ]]; then
    echo "warden: bad WARDEN_NET_ALLOW" >&2
    exit 2
  fi
  ALLOW_IP="${ALLOW%%:*}"
  ALLOW_PORT="${ALLOW##*:}"
  iptables -P OUTPUT DROP
  iptables -P INPUT DROP
  iptables -P FORWARD DROP
  iptables -A OUTPUT -o lo -j ACCEPT
  iptables -A INPUT -i lo -j ACCEPT
  iptables -A OUTPUT -d "$ALLOW_IP" -p tcp --dport "$ALLOW_PORT" -j ACCEPT
  iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT || \
    iptables -A INPUT -p tcp --sport "$ALLOW_PORT" -s "$ALLOW_IP" -j ACCEPT
fi

# Extra env file: KEY=value lines (no shell expansion)
ENV_FILE="$STAGE/.extra-env"
ENV_ARGS=()
if [[ -f "$ENV_FILE" ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "$line" || "$line" == \#* ]] && continue
    ENV_ARGS+=("$line")
  done < "$ENV_FILE"
fi

exec chroot "$ROOT" /usr/bin/env -i \
  HOME=/profile \
  TMPDIR=/tmp \
  PYTHONNOUSERSITE=1 \
  PYTHONPYCACHEPREFIX=/tmp/pyc \
  PATH="${WARDEN_PATH:-${FSAGENT_JAIL_PATH:-/usr/local/bin:/usr/bin:/bin}}" \
  LANG=C.UTF-8 \
  LC_ALL=C.UTF-8 \
  HERMES_HOME=/profile/harness \
  "${ENV_ARGS[@]}" \
  /bin/bash -c 'cd /profile; exec "$@"' -- "$@"
