#!/usr/bin/env bash
# HPX NOVA TUNNEL ENGINE installer — isolated from hpx-tunnel-engine (Pulse).
set -euo pipefail

ENGINE_NAME="HPX NOVA TUNNEL ENGINE"
BIN_PATH="${HPX_NOVA_ENGINE_BIN:-/usr/local/bin/hpx-nova-tunnel-engine}"
VERSION_PIN_URL="${HPX_NOVA_VERSION_URL:-https://raw.githubusercontent.com/pooyahpx/HPXPANEL/main/scripts/hpx-nova-tunnel-engine.version}"
REPO="${HPX_NOVA_ENGINE_REPO:-pooyahpx/HPXPANEL}"

arch_raw="$(uname -m)"
case "$arch_raw" in
  x86_64|amd64) arch="amd64" ;;
  aarch64|arm64) arch="arm64" ;;
  *) echo "Unsupported arch: $arch_raw" >&2; exit 1 ;;
esac

if [[ -n "${HPX_NOVA_TUNNEL_ENGINE_VERSION:-}" ]]; then
  ver="${HPX_NOVA_TUNNEL_ENGINE_VERSION#v}"
else
  ver=""
  if [[ -n "${PANEL_URL:-}" ]]; then
    ver="$(curl --http1.1 -fsSL --connect-timeout 8 --max-time 25 "${PANEL_URL%/}/api/hpx_nova/agent/engine/VERSION" 2>/dev/null | tr -d '[:space:]' | sed 's/^v//' || true)"
  fi
  if [[ ! "$ver" =~ ^[0-9]+(\.[0-9]+)+$ ]]; then
    ver="$(curl --http1.1 -fsSL "$VERSION_PIN_URL" | tr -d '[:space:]' | sed 's/^v//')"
  fi
fi
[[ -n "$ver" ]] || { echo "Could not resolve Nova engine version" >&2; exit 1; }

tag="hpx-nova-tunnel-engine-v${ver}"
asset="hpx-nova-tunnel-engine_linux_${arch}.tar.gz"
base="https://github.com/${REPO}/releases/download/${tag}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# fetch ARCHIVE_URL SUMS_URL — keeps the archive only when its checksum matches.
fetch() {
  local want have
  curl --http1.1 -fsSL --connect-timeout 10 --max-time 300 "$1" -o "$work/engine.tgz" || return 1
  curl --http1.1 -fsSL --connect-timeout 10 --max-time 30 "$2" -o "$work/SHA256SUMS" || return 1
  want="$(awk -v a="$asset" '{n=$2; sub(/^.*[\/*]/,"",n)} n==a {print $1; exit}' "$work/SHA256SUMS")"
  have="$(sha256sum "$work/engine.tgz" | awk '{print $1}')"
  [[ -n "$want" && "$want" == "$have" ]] || { echo "Checksum mismatch: $1" >&2; return 1; }
}

mirror="${PANEL_URL:+${PANEL_URL%/}/api/hpx_nova/agent/engine}"
if [[ -n "$mirror" ]] && fetch "$mirror/$arch" "$mirror/SHA256SUMS"; then
  :
elif fetch "$base/$asset" "$base/SHA256SUMS"; then
  :
else
  echo "Could not download ${asset} (${tag})" >&2
  exit 1
fi
tar --no-same-owner -xzf "$work/engine.tgz" -C "$work"

bin="$(find "$work" -type f -name 'hpx-nova-tunnel-engine' | head -1)"
[[ -n "$bin" ]] || { echo "${ENGINE_NAME} binary missing in archive" >&2; exit 1; }

chmod 755 "$bin"
"$bin" --version >/dev/null || { echo "${ENGINE_NAME} does not run on this server" >&2; exit 1; }
# Replace in one step so a running tunnel never sees a missing or half-written file.
install -m 755 "$bin" "${BIN_PATH}.new"
mv -f "${BIN_PATH}.new" "$BIN_PATH"
echo "${ENGINE_NAME} installed: $BIN_PATH (v${ver})"
"$BIN_PATH" --version 2>/dev/null || "$BIN_PATH" -V 2>/dev/null || true
