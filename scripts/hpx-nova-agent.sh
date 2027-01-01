#!/usr/bin/env bash
# HPX Nova agent — NEVER touches Pulse (hpx-pulse-agent / hpx-tunnel-engine).
set -euo pipefail

STATE_DIR="${HPX_NOVA_STATE_DIR:-/var/lib/hpx-nova}"
CONF_DIR="${HPX_NOVA_CONF_DIR:-/etc/hpx-nova}"
RUN_DIR="${HPX_NOVA_RUN_DIR:-/run/hpx-nova}"
UNIT_DIR="${HPX_NOVA_UNIT_DIR:-/etc/systemd/system}"
ENGINE_BIN="${HPX_NOVA_ENGINE_BIN:-/usr/local/bin/hpx-nova-tunnel-engine}"
AGENT_BIN="${HPX_NOVA_AGENT_BIN:-/usr/local/bin/hpx-nova-agent}"
UNIT_NAME="hpx-nova-tunnel-engine"
AGENT_UNIT="hpx-nova-agent"
AGENT_KEY_FILE="${STATE_DIR}/agent.key"
SIDE_FILE="${STATE_DIR}/side"
NOVA_ID_FILE="${STATE_DIR}/nova_id"
PANEL_FILE="${STATE_DIR}/panel_url"
REVOKED_FILE="${STATE_DIR}/revoked_count"
UPGRADE_STAMP="${STATE_DIR}/engine_upgrade_failed"
CONF_FILE="${CONF_DIR}/config.toml"
AGENT_GITHUB_URL="https://raw.githubusercontent.com/pooyahpx/HPXPANEL/main/scripts/hpx-nova-agent.sh"

PANEL_URL="${PANEL_URL:-$(cat "$PANEL_FILE" 2>/dev/null || true)}"
JOIN_TOKEN="${JOIN_TOKEN:-}"
SIDE="${SIDE:-}"
HTTP_CODE=""
HTTP_BODY=""

log() { echo "[hpx-nova-agent] $*"; }
die() { log "ERROR: $*"; exit 1; }

need_root() { [[ "$(id -u)" -eq 0 ]] || die "run as root"; }

need_python() {
  command -v python3 >/dev/null 2>&1 && return 0
  log "installing python3"
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 >/dev/null 2>&1 || true
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y -q python3 >/dev/null 2>&1 || true
  elif command -v yum >/dev/null 2>&1; then
    yum install -y -q python3 >/dev/null 2>&1 || true
  fi
  command -v python3 >/dev/null 2>&1 || die "python3 required — install it and run the command again"
}

# json_get KEY  (JSON on stdin) — prints "" for null or a missing key.
json_get() {
  python3 -c '
import json, sys
value = json.load(sys.stdin).get(sys.argv[1])
if isinstance(value, bool):
    value = "1" if value else "0"
sys.stdout.write("" if value is None else str(value))' "$1"
}

# json_obj key value key value ... — a JSON object, escaped; "null" stays null.
json_obj() {
  python3 -c '
import json, sys
a = sys.argv[1:]
out = {}
for k, v in zip(a[::2], a[1::2]):
    out[k] = None if v == "null" else v
if out.get("latency_ms") is not None:
    out["latency_ms"] = float(out["latency_ms"])
print(json.dumps(out))' "$@"
}

# request METHOD PATH [BODY] → HTTP_CODE / HTTP_BODY
request() {
  local method="$1" path="$2" body="${3:-}" tmp
  local args=(--http1.1 -sS --connect-timeout 10 --max-time 40 -X "$method" -H "Content-Type: application/json")
  if [[ -f "$AGENT_KEY_FILE" ]]; then
    args+=(-H "X-HPX-Nova-Side: ${SIDE}" -H "X-HPX-Nova-Agent-Key: $(cat "$AGENT_KEY_FILE")")
  fi
  [[ -n "$body" ]] && args+=(-d "$body")
  tmp="$(mktemp)"
  HTTP_CODE="$(curl "${args[@]}" -o "$tmp" -w '%{http_code}' "${PANEL_URL%/}${path}" 2>/dev/null)" || HTTP_CODE="000"
  HTTP_BODY="$(cat "$tmp")"
  rm -f "$tmp"
  [[ "$HTTP_CODE" == 2* ]]
}

engine_installed_version() {
  [[ -x "$ENGINE_BIN" ]] || return 0
  { "$ENGINE_BIN" --version 2>/dev/null || true; } | grep -oE '[0-9]+(\.[0-9]+)+' | head -1 || true
}

install_engine() {
  local want="${1:-}" script
  log "installing HPX NOVA TUNNEL ENGINE ${want:+v$want}"
  script="$(mktemp)"
  if ! curl --http1.1 -fsSL --connect-timeout 10 --max-time 60 \
      "${PANEL_URL%/}/api/hpx_nova/agent/engine-install.sh" -o "$script"; then
    rm -f "$script"
    log "could not download the engine installer from the panel"
    return 1
  fi
  if ! PANEL_URL="$PANEL_URL" HPX_NOVA_TUNNEL_ENGINE_VERSION="$want" HPX_NOVA_ENGINE_BIN="$ENGINE_BIN" bash "$script"; then
    rm -f "$script"
    return 1
  fi
  rm -f "$script"
  [[ -x "$ENGINE_BIN" ]]
}

# Move to the version the panel pins. Returns 0 only when the binary changed.
maybe_upgrade_engine() {
  local want="$1" have now last
  have="$(engine_installed_version)"
  [[ -n "$want" && "$want" != "$have" ]] || return 1
  now="$(date +%s)"
  last="$(cat "$UPGRADE_STAMP" 2>/dev/null || echo 0)"
  (( now - last >= 600 )) || return 1
  log "engine v${have:-none} → v${want}"
  if install_engine "$want" && [[ "$(engine_installed_version)" == "$want" ]]; then
    rm -f "$UPGRADE_STAMP"
    return 0
  fi
  echo "$now" >"$UPGRADE_STAMP"
  log "engine upgrade failed — keeping the current engine, next try in 10 minutes"
  return 1
}

write_engine_unit() {
  cat >"${UNIT_DIR}/${UNIT_NAME}.service" <<EOF
[Unit]
Description=HPX NOVA TUNNEL ENGINE
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=${ENGINE_BIN} run -c ${CONF_FILE}
Restart=always
RestartSec=3
LimitNOFILE=1048576
RuntimeDirectory=hpx-nova
RuntimeDirectoryPreserve=yes
AmbientCapabilities=CAP_NET_ADMIN CAP_NET_RAW CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
EOF
}

write_agent_unit() {
  cat >"${UNIT_DIR}/${AGENT_UNIT}.service" <<EOF
[Unit]
Description=HPX Nova agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=${AGENT_BIN} loop
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
}

# The join command pipes this script into bash, so there is no file to copy then.
install_self() {
  local tmp src="${BASH_SOURCE[0]:-}"
  tmp="$(mktemp)"
  if [[ -f "$src" && "$src" == *.sh ]]; then
    cp "$src" "$tmp"
  elif ! curl --http1.1 -fsSL --connect-timeout 10 --max-time 60 "${PANEL_URL%/}/api/hpx_nova/agent/hpx-nova-agent.sh" -o "$tmp" \
    && ! curl --http1.1 -fsSL --connect-timeout 10 --max-time 60 "$AGENT_GITHUB_URL" -o "$tmp"; then
    rm -f "$tmp"
    die "could not download the agent script"
  fi
  bash -n "$tmp" || { rm -f "$tmp"; die "downloaded agent script is damaged"; }
  install -m 755 "$tmp" "${AGENT_BIN}.new"
  mv -f "${AGENT_BIN}.new" "$AGENT_BIN"
  rm -f "$tmp"
}

engine_active() { systemctl is-active --quiet "${UNIT_NAME}.service" 2>/dev/null; }

restart_engine() {
  write_engine_unit
  systemctl daemon-reload
  systemctl enable "${UNIT_NAME}.service" >/dev/null 2>&1 || true
  # restart, not "enable --now": a running engine must pick up the new config.
  systemctl restart "${UNIT_NAME}.service"
}

stop_engine() {
  systemctl disable --now "${UNIT_NAME}.service" >/dev/null 2>&1 || true
}

# Returns 0 only when the file on disk changed.
apply_config() {
  local toml="$1" tmp
  mkdir -p "$CONF_DIR" "$RUN_DIR" "$STATE_DIR"
  tmp="$(mktemp "${CONF_FILE}.XXXXXX")"
  printf '%s\n' "$toml" >"$tmp"
  chmod 600 "$tmp"
  if cmp -s "$tmp" "$CONF_FILE" 2>/dev/null; then
    rm -f "$tmp"
    return 1
  fi
  mv -f "$tmp" "$CONF_FILE"
  return 0
}

# Iran accepts the lanes and the users, so an active firewall must let both in.
open_iran_firewall() {
  [[ "$SIDE" == "iran" && -f "$CONF_FILE" ]] || return 0
  local port proto=tcp spec
  grep -qE '^carrier = "(quic|quicv2|kcp)"' "$CONF_FILE" && proto=udp
  {
    sed -nE "s#^tunnel_listen = \".*:([0-9]+)\"#\1/${proto}#p" "$CONF_FILE"
    awk '/^\[\[/{f=($0=="[[forward]]")} f && /^listen = /' "$CONF_FILE" | sed -nE 's#.*:([0-9]+)"#\1/tcp#p'
  } | sort -u | while read -r spec; do
    port="${spec%/*}"
    [[ -n "$port" ]] || continue
    if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi '^Status: active'; then
      ufw allow "$spec" >/dev/null 2>&1 || true
    elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
      firewall-cmd --permanent --add-port="$spec" >/dev/null 2>&1 || true
      firewall-cmd --add-port="$spec" >/dev/null 2>&1 || true
    fi
  done
}

# Prints "STATUS|LATENCY|MESSAGE" from the live engine, not from the agent being up.
link_report() {
  if ! engine_active; then
    local why
    why="$(journalctl -u "${UNIT_NAME}.service" -n 15 --no-pager -o cat 2>/dev/null | grep -iE 'error|fail|denied|in use' | tail -1 | cut -c1-200 || true)"
    printf 'error|null|%s: engine is not running%s' "$SIDE" "${why:+ — $why}"
    return 0
  fi
  { "$ENGINE_BIN" status -c "$CONF_FILE" --json 2>/dev/null || true; } | python3 -c '
import json, sys
side = sys.argv[1]
try:
    s = json.load(sys.stdin)
except Exception:
    print(f"unhealthy|null|{side}: engine is starting", end="")
    raise SystemExit
up, want = s.get("lanes_up", 0), s.get("target_lanes", 0)
rtts = [l["rtt_ms"] for l in s.get("links", []) if l.get("rtt_ms") is not None]
lat = f"{min(rtts):.1f}" if rtts else "null"
if up:
    print(f"running|{lat}|Nova link up — {up}/{want} lanes", end="")
else:
    print(f"unhealthy|null|{side}: engine is running but no lane reached the other server — check the tunnel port and firewall on Iran", end="")
' "$SIDE"
}

heartbeat() {
  local report status rest latency message
  report="$(link_report)"
  status="${report%%|*}"; rest="${report#*|}"
  latency="${rest%%|*}"; message="${rest#*|}"
  request POST /api/hpx_nova/agent/heartbeat "$(json_obj \
    host "$(hostname -f 2>/dev/null || hostname || echo unknown)" \
    status "$status" latency_ms "$latency" message "$message" \
    engine_version "$(engine_installed_version)")" || log "heartbeat failed (HTTP ${HTTP_CODE})"
}

claim() {
  need_root
  [[ -n "$PANEL_URL" && -n "$JOIN_TOKEN" && -n "$SIDE" ]] || die "PANEL_URL, JOIN_TOKEN, SIDE required"
  [[ "$SIDE" == "iran" || "$SIDE" == "abroad" ]] || die "SIDE must be iran or abroad"
  need_python
  mkdir -p "$STATE_DIR" "$CONF_DIR" "$RUN_DIR"
  chmod 700 "$STATE_DIR" "$CONF_DIR"
  # Engine first: a failed download must not burn the one-time join token.
  install_engine "" || die "engine install failed"
  install_self
  systemctl stop "${AGENT_UNIT}.service" >/dev/null 2>&1 || true
  request POST /api/hpx_nova/agent/claim "$(json_obj join_token "$JOIN_TOKEN" side "$SIDE" \
    host "$(hostname -f 2>/dev/null || hostname || echo unknown)")" \
    || die "claim failed (HTTP ${HTTP_CODE}) ${HTTP_BODY:0:200}"
  local payload="$HTTP_BODY" agent_key nova_id config_toml
  agent_key="$(json_get agent_key <<<"$payload")"
  nova_id="$(json_get nova_id <<<"$payload")"
  config_toml="$(json_get config_toml <<<"$payload")"
  [[ -n "$agent_key" && -n "$nova_id" && -n "$config_toml" ]] || die "claim answer is incomplete"
  (umask 077; printf '%s' "$agent_key" >"$AGENT_KEY_FILE")
  printf '%s' "$SIDE" >"$SIDE_FILE"
  printf '%s' "$nova_id" >"$NOVA_ID_FILE"
  printf '%s' "${PANEL_URL%/}" >"$PANEL_FILE"
  rm -f "$REVOKED_FILE"
  apply_config "$config_toml" || true
  "$ENGINE_BIN" check -c "$CONF_FILE" >/dev/null || die "the engine refused this config: $("$ENGINE_BIN" check -c "$CONF_FILE" 2>&1 | tail -1)"
  open_iran_firewall
  write_agent_unit
  restart_engine
  systemctl enable "${AGENT_UNIT}.service" >/dev/null 2>&1 || true
  systemctl restart "${AGENT_UNIT}.service"
  sleep 3
  log "Nova #${nova_id} claimed on side=${SIDE}"
  log "$(link_report | cut -d'|' -f3-)"
  log "agent runs in the background — status: ${AGENT_BIN} status"
}

ack() { request POST /api/hpx_nova/agent/ack "$(json_obj command "$1")" || true; }

sync_once() {
  [[ -f "$AGENT_KEY_FILE" && -f "$SIDE_FILE" ]] || die "not claimed"
  [[ -n "$PANEL_URL" ]] || die "panel address unknown — run the join command again"
  SIDE="$(cat "$SIDE_FILE")"
  if ! request GET /api/hpx_nova/agent/config; then
    if [[ "$HTTP_CODE" == "401" ]]; then
      # Deleted or re-issued in the panel. Ask several times before believing it.
      local n
      n="$(( $(cat "$REVOKED_FILE" 2>/dev/null || echo 0) + 1 ))"
      echo "$n" >"$REVOKED_FILE"
      if (( n >= 5 )); then
        log "the panel no longer knows this agent — stopping the tunnel"
        stop_engine
      fi
    fi
    log "config fetch failed (HTTP ${HTTP_CODE})"
    return 0
  fi
  rm -f "$REVOKED_FILE"
  local cfg="$HTTP_BODY" toml cmd enabled changed=0
  toml="$(json_get config_toml <<<"$cfg")"
  cmd="$(json_get command <<<"$cfg")"
  enabled="$(json_get enabled <<<"$cfg")"
  if [[ "$cmd" == "leave" || "$cmd" == "stop" || "$enabled" == "0" ]]; then
    stop_engine
    [[ -z "$cmd" ]] || ack "$cmd"
    return 0
  fi
  if maybe_upgrade_engine "$(json_get engine_version <<<"$cfg")"; then changed=1; fi
  if [[ -n "$toml" ]] && apply_config "$toml"; then changed=1; fi
  if [[ "$changed" == 1 || "$cmd" == "start" || "$cmd" == "restart" ]] || ! systemctl is-enabled --quiet "${UNIT_NAME}.service" 2>/dev/null; then
    open_iran_firewall
    restart_engine
    [[ -z "$cmd" ]] || ack "$cmd"
    sleep 3
  fi
  heartbeat
}

loop() {
  log "heartbeat loop started"
  while true; do
    (sync_once) || log "sync failed (will retry)"
    sleep 20
  done
}

status() {
  SIDE="$(cat "$SIDE_FILE" 2>/dev/null || echo '?')"
  log "nova_id=$(cat "$NOVA_ID_FILE" 2>/dev/null || echo '?') side=${SIDE} engine=v$(engine_installed_version)"
  log "$(link_report | cut -d'|' -f3-)"
  systemctl --no-pager --full status "$UNIT_NAME" "$AGENT_UNIT" || true
}

usage() {
  cat <<EOF
HPX Nova agent (isolated from Pulse)

Usage:
  JOIN_TOKEN=... SIDE=iran|abroad PANEL_URL=https://panel bash $0
  $0 sync
  $0 status
  $0 install-engine
EOF
}

main() {
  local cmd="${1:-}"
  case "$cmd" in
    ""|join|claim) claim ;;
    sync) need_root; sync_once ;;
    status) status ;;
    install-engine) need_root; [[ -n "$PANEL_URL" ]] || die "PANEL_URL required"; install_engine "" || die "engine install failed" ;;
    loop) need_root; loop ;;
    -h|--help|help) usage ;;
    *) usage; exit 1 ;;
  esac
}

main "$@"
