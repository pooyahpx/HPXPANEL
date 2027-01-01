import hashlib
import json
import secrets
from datetime import UTC, datetime as dt, timedelta as td

from sqlalchemy.exc import IntegrityError

from app.core.hosts import host_manager
from app.db import AsyncSession
from app.db.crud.general import get_jwt_secret_key
from app.db.crud.host import get_hosts
from app.db.crud.hpx_pulse import (
    create_hpx_pulse,
    delete_hpx_pulse,
    get_hpx_pulse_by_agent_key_hash,
    get_hpx_pulse_by_id,
    get_hpx_pulse_by_join_token_hash,
    get_hpx_pulse_usage_by_pulse,
    get_hpx_pulses,
    list_pending_delete_hpx_pulses,
    set_join_token,
    update_hpx_pulse,
    upsert_hpx_pulse_usage_sample,
)
from app.db.models import HpxPulse, HpxPulseStatus
from app.models.admin import AdminDetails
from app.models.hpx_pulse import (
    HpxPulseActionResponse,
    HpxPulseAgentAckRequest,
    HpxPulseAgentBootstrap,
    HpxPulseAgentClaimRequest,
    HpxPulseAgentConfigResponse,
    HpxPulseAgentHeartbeatRequest,
    HpxPulseCreate,
    HpxPulseDiagnoseResponse,
    HpxPulsePathPingRequest,
    HpxPulsePathPingResponse,
    HpxPulseResponse,
    HpxPulsesResponse,
    HpxPulseUpdate,
    PulseAdviseRequest,
    PulseAdviseResponse,
    PulseSpoofConfig,
    PulseUsageShareQuery,
    PulseUsageShareResponse,
)
from app.operation import BaseOperation
from app.services.hpx_pulse.advisor import (
    advise,
    assert_spoof_direct_only,
    default_spoof_config,
    profile_meta,
)
from app.services.hpx_pulse.config_linker import (
    forward_listen_ports,
    host_belongs_to_other_pulse,
    rewrite_host_addresses_to_iran,
    rewrite_host_ip_change,
    scan_hosts_for_pulse,
)
from app.services.hpx_pulse.diagnose import (
    PulseDiagCheck,
    checks_from_linked_hosts,
    diagnose_pulse_record,
    diagnose_summary,
)
from app.services.hpx_pulse.engine_mirror import agent_assets_base, engine_version
from app.services.hpx_pulse.port_guard import find_iran_port_conflicts, merge_peer_forward_ports
from app.services.hpx_pulse.tcp_autofix import extreme_profile_update, should_autofix_tcp_extreme
from app.services.hpx_pulse.traffic import (
    build_pulse_usage_share,
    compute_counter_delta,
    default_usage_window,
    floor_sample_bucket,
    should_accept_traffic_side,
)
from app.utils.logger import get_logger

logger = get_logger("hpx-pulse")

# Soft-delete: agents must fetch `leave` before the row is hard-deleted.
PENDING_DELETE_MARKER = "__pending_delete__"
PENDING_DELETE_GRACE = td(minutes=2)


def _is_pending_delete(db_pulse: HpxPulse) -> bool:
    return bool(db_pulse.message and str(db_pulse.message).startswith(PENDING_DELETE_MARKER))


async def _reap_pending_deletes(db: AsyncSession) -> int:
    """Hard-delete pulses whose agents have left (or grace elapsed)."""
    rows = await list_pending_delete_hpx_pulses(db)
    removed = 0
    now = dt.now(UTC)
    for pulse in rows:
        iran_gone = not pulse.iran_agent_key_hash
        abroad_gone = not pulse.abroad_agent_key_hash
        changed = pulse.last_status_change
        if changed is not None and changed.tzinfo is None:
            changed = changed.replace(tzinfo=UTC)
        aged_out = changed is None or (now - changed) >= PENDING_DELETE_GRACE
        if (iran_gone and abroad_gone) or aged_out:
            logger.info(
                "reaping pending-delete pulse #%s (iran_gone=%s abroad_gone=%s aged=%s)",
                pulse.id,
                iran_gone,
                abroad_gone,
                aged_out,
            )
            await delete_hpx_pulse(db, pulse)
            removed += 1
    if removed:
        await db.commit()
    return removed


from app.services.hpx_pulse.healer import AGENT_STALE_SECONDS, _agent_stale
from app.services.hpx_pulse.tunnel_render import effective_carrier, mint_tunnel_token, render_for_side
from app.utils.crypto import decrypt_secret, encrypt_secret, hash_api_key
from app.utils.helpers import resolve_panel_base_url

JOIN_TOKEN_TTL_HOURS = 24
# Speed-test UI polls every 3s; expire queued path_ping so it cannot spin forever.
PATH_PING_QUEUED_TTL_SEC = 90


async def _panel_urls_for_agents(panel_url: str | None) -> tuple[str | None, str | None]:
    """Return (panel_url, panel_url_fallback_with_ip) for agent auto-recovery after domain changes."""
    resolved = (panel_url or "").rstrip("/") or None
    if not resolved:
        return None, None
    fallback = None
    try:
        from app.services.hpx_tunnel.manager import resolve_panel_public_ip

        ip, _src = await resolve_panel_public_ip(resolved)
        if ip:
            fallback = _url_with_host(resolved, ip)
            if fallback and fallback.rstrip("/") == resolved:
                fallback = None
    except Exception:
        logger.debug("Could not resolve panel IP fallback", exc_info=True)
    return resolved, fallback


def _agent_online(last_seen: dt | None) -> bool:
    return not _agent_stale(last_seen, threshold=AGENT_STALE_SECONDS)

# Edits to any of these change what the tunnel agents must run (or where they connect), so the
# running tunnel has to be torn down and agents rejoin with fresh tokens.
HARD_UPDATE_KEYS = frozenset(
    {
        "iran_public_ip",
        "abroad_public_ip",
        "control_port",
        "port_forwards",
        "profile_id",
        "tunnel_mode",
        "domain",
        "sni_hint",
        "carrier",
        "preset",
        "spoof_config",
    }
)
_NON_NULLABLE_UPDATE_KEYS = frozenset(
    {
        "name",
        "iran_public_ip",
        "abroad_public_ip",
        "goal",
        "profile_id",
        "control_port",
        "port_forwards",
        "enabled",
        "auto_heal_enabled",
        "auto_failover",
        "auto_failback",
        "priority",
    }
)
_STRIPPED_TEXT_KEYS = frozenset({"iran_public_ip", "abroad_public_ip", "domain", "sni_hint"})
HARD_CHANGE_MESSAGE = "Config changed — agents disconnecting; rejoin with new tokens"
REGENERATE_MESSAGE = "Join tokens regenerated — agents disconnecting; rejoin with new tokens"
GITHUB_AGENT_SCRIPT = "https://raw.githubusercontent.com/pooyahpx/HPXPANEL/main/scripts/hpx-pulse-agent.sh"
_JOIN_CURL = "--http1.1 --connect-timeout 20 --max-time 120 -fsSL"


def _mint_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def _config_hash(toml: str, side: str, pulse_id: int) -> str:
    canonical = json.dumps({"toml": toml, "side": side, "pulse_id": pulse_id}, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _panel_base(panel_url: str | None) -> str:
    return (panel_url or "https://YOUR_PANEL_HOST").rstrip("/")


def _url_with_host(panel_url: str | None, host: str) -> str:
    """Keep scheme/port from panel_url but replace hostname with host (usually public IP)."""
    from urllib.parse import urlparse, urlunparse

    raw = _panel_base(panel_url)
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    scheme = parsed.scheme or "https"
    port = parsed.port
    if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    return urlunparse((scheme, netloc, "", "", "", ""))


def _build_join_command_github(
    panel_url: str | None,
    token: str,
    side: str,
    *,
    insecure: bool = False,
) -> str:
    base = _panel_base(panel_url)
    env = "HPX_PREFER_GITHUB=1 " if side == "iran" else ""
    insecure_flag = " --insecure" if insecure else ""
    return (
        f"curl {_JOIN_CURL} \\\n"
        f"  {GITHUB_AGENT_SCRIPT} | \\\n"
        f"  sudo env {env}bash -s -- join {token} \\\n"
        f"  --panel-url {base} --side {side}{insecure_flag}"
    )


def _build_join_command_panel(panel_url: str | None, token: str, side: str, *, insecure: bool = False) -> str:
    base = _panel_base(panel_url)
    panel_script = f"{base}/api/hpx_pulse/agent/hpx-pulse-agent.sh"
    runner = "sudo env HPX_PREFER_GITHUB=1 bash" if side == "iran" else "sudo bash"
    insecure_flag = " --insecure" if insecure else ""
    return (
        f"curl {_JOIN_CURL} \\\n"
        f"  {panel_script} | \\\n"
        f"  {runner} -s -- join {token} \\\n"
        f"  --panel-url {base} --side {side}{insecure_flag}"
    )


def _build_join_command(panel_url: str | None, token: str, side: str) -> str:
    """Primary install command (GitHub bootstrap — works from Iran)."""
    return _build_join_command_github(panel_url, token, side)


def _pulse_status(db_pulse: HpxPulse) -> str:
    iran = bool(db_pulse.iran_agent_key_hash)
    abroad = bool(db_pulse.abroad_agent_key_hash)
    if iran and abroad:
        return db_pulse.status.value if hasattr(db_pulse.status, "value") else str(db_pulse.status)
    if iran or abroad:
        return HpxPulseStatus.partial.value
    return HpxPulseStatus.pending_claim.value


def _to_response(db_pulse: HpxPulse) -> HpxPulseResponse:
    advice = None
    if db_pulse.advice_json:
        try:
            advice = PulseAdviseResponse.model_validate(db_pulse.advice_json)
        except Exception:
            advice = None
    data = {
        "id": db_pulse.id,
        "name": db_pulse.name,
        "status": _pulse_status(db_pulse),
        "enabled": db_pulse.enabled,
        "engine": db_pulse.engine,
        "profile_id": db_pulse.profile_id,
        "goal": db_pulse.goal,
        "tunnel_mode": db_pulse.tunnel_mode,
        "carrier": effective_carrier(db_pulse.tunnel_mode, db_pulse.carrier),
        "preset": db_pulse.preset,
        "iran_public_ip": db_pulse.iran_public_ip,
        "abroad_public_ip": db_pulse.abroad_public_ip,
        "control_port": db_pulse.control_port,
        "local_ip_iran": db_pulse.local_ip_iran,
        "local_ip_abroad": db_pulse.local_ip_abroad,
        "port_forwards": db_pulse.port_forwards or [],
        "domain": db_pulse.domain,
        "sni_hint": db_pulse.sni_hint,
        "note": db_pulse.note,
        "spoof_config": getattr(db_pulse, "spoof_config", None),
        "advice": advice,
        "iran_claimed": bool(db_pulse.iran_agent_key_hash),
        "abroad_claimed": bool(db_pulse.abroad_agent_key_hash),
        "iran_agent_online": bool(db_pulse.iran_agent_key_hash)
        and _agent_online(db_pulse.iran_agent_last_seen),
        "abroad_agent_online": bool(db_pulse.abroad_agent_key_hash)
        and _agent_online(db_pulse.abroad_agent_last_seen),
        "iran_agent_host": db_pulse.iran_agent_host,
        "abroad_agent_host": db_pulse.abroad_agent_host,
        "iran_agent_last_seen": db_pulse.iran_agent_last_seen,
        "abroad_agent_last_seen": db_pulse.abroad_agent_last_seen,
        "iran_join_expires_at": db_pulse.iran_join_token_expires_at if not db_pulse.iran_agent_key_hash else None,
        "abroad_join_expires_at": db_pulse.abroad_join_token_expires_at if not db_pulse.abroad_agent_key_hash else None,
        "message": db_pulse.message,
        "latency_ms": db_pulse.latency_ms,
        "packet_loss_pct": db_pulse.packet_loss_pct,
        "auto_restart_interval_minutes": db_pulse.auto_restart_interval_minutes,
        "last_auto_restart_at": db_pulse.last_auto_restart_at,
        "auto_heal_enabled": db_pulse.auto_heal_enabled,
        "last_heal_at": db_pulse.last_heal_at,
        "last_heal_action": db_pulse.last_heal_action,
        "last_health_check": db_pulse.last_health_check,
        "backup_pulse_id": db_pulse.backup_pulse_id,
        "auto_failover": db_pulse.auto_failover,
        "auto_failback": db_pulse.auto_failback,
        "failover_active": db_pulse.failover_active,
        "priority": db_pulse.priority,
        "last_failover_at": db_pulse.last_failover_at,
        "created_at": db_pulse.created_at,
        "path_ping": _expire_path_ping_in_memory(db_pulse),
        "bytes_up": int(getattr(db_pulse, "bytes_up", 0) or 0),
        "bytes_down": int(getattr(db_pulse, "bytes_down", 0) or 0),
    }
    return HpxPulseResponse.model_validate(data)


def _normalize_pulse_value(key: str, value):
    if key in _STRIPPED_TEXT_KEYS:
        return (value or "").strip()
    if key == "port_forwards":
        return [str(item).strip() for item in (value or [])]
    return value


def _changed_hard_keys(db_pulse: HpxPulse, update_data: dict) -> set[str]:
    """Hard fields in the update whose value really differs from what's stored."""
    changed: set[str] = set()
    for key in HARD_UPDATE_KEYS & update_data.keys():
        if _normalize_pulse_value(key, update_data[key]) != _normalize_pulse_value(key, getattr(db_pulse, key, None)):
            changed.add(key)
    return changed


def _command_kind(cmd: str | None) -> str:
    c = (cmd or "").strip().lower()
    if not c:
        return "idle"
    if c == "leave" or c.startswith("leave"):
        return "leave"
    if c.startswith(("pp:", "path-ping")):
        return "path_ping"
    return "other"


def _can_queue_command(db_pulse: HpxPulse, side: str, *, incoming: str | None = None) -> bool:
    """A claimed agent can take a new command unless a higher-priority command is pending.

    Priority: leave > path_ping > other.
    Sync/Diagnose must not clobber an in-flight speed test (`pp:*`).
    """
    key = db_pulse.iran_agent_key_hash if side == "iran" else db_pulse.abroad_agent_key_hash
    if not key:
        return False
    current = db_pulse.iran_agent_command if side == "iran" else db_pulse.abroad_agent_command
    current_kind = _command_kind(current)
    if current_kind == "leave":
        return False
    if current_kind == "path_ping":
        return _command_kind(incoming) in {"leave", "path_ping"}
    return True


def _is_leaving(db_pulse: HpxPulse) -> bool:
    return "leave" in {
        _command_kind(db_pulse.iran_agent_command),
        _command_kind(db_pulse.abroad_agent_command),
    }


def _path_ping_payload(db_pulse: HpxPulse) -> dict | None:
    report = db_pulse.diag_report if isinstance(db_pulse.diag_report, dict) else None
    if not report:
        return None
    pp = report.get("path_ping")
    return dict(pp) if isinstance(pp, dict) else None


def _expire_path_ping_in_memory(db_pulse: HpxPulse) -> dict | None:
    """Return path_ping for API responses, marking stale queued samples as timed out."""
    pp = _path_ping_payload(db_pulse)
    if not pp or pp.get("status") != "queued":
        return pp
    try:
        ts = int(pp.get("ts") or 0)
    except (TypeError, ValueError):
        ts = 0
    if not ts:
        return pp
    age = int(dt.now(UTC).timestamp()) - ts
    if age <= PATH_PING_QUEUED_TTL_SEC:
        return pp
    expired = {
        **pp,
        "status": "error",
        "detail": f"timed out after {PATH_PING_QUEUED_TTL_SEC}s waiting for agent samples",
    }
    return expired


async def _persist_expired_path_ping(db: AsyncSession, db_pulse: HpxPulse) -> HpxPulse:
    """Persist timed-out path_ping and clear leftover pp:* commands so Sync can run again."""
    expired = _expire_path_ping_in_memory(db_pulse)
    current = _path_ping_payload(db_pulse)
    if not expired or not current or current.get("status") != "queued" or expired.get("status") != "error":
        return db_pulse
    existing = db_pulse.diag_report if isinstance(db_pulse.diag_report, dict) else {}
    update: dict = {"diag_report": {**existing, "path_ping": expired}}
    if _command_kind(db_pulse.iran_agent_command) == "path_ping":
        update["iran_agent_command"] = None
    if _command_kind(db_pulse.abroad_agent_command) == "path_ping":
        update["abroad_agent_command"] = None
    return await update_hpx_pulse(db, db_pulse, update)


def _desired_status(db_pulse: HpxPulse) -> str:
    if not db_pulse.enabled:
        return HpxPulseStatus.stopped.value
    return HpxPulseStatus.running.value


class HpxPulseOperation(BaseOperation):
    async def _panel_url(self, request_base: str | None = None) -> str | None:
        return await resolve_panel_base_url(prefer=request_base)

    async def _secret_key(self, db: AsyncSession) -> str:
        return await get_jwt_secret_key(db)

    async def _encrypt_token(self, db: AsyncSession, token: str) -> str:
        secret = await self._secret_key(db)
        return encrypt_secret(token, secret)

    async def _decrypt_token(self, db: AsyncSession, db_pulse: HpxPulse) -> str:
        secret = await self._secret_key(db)
        return decrypt_secret(db_pulse.token_encrypted, secret)

    async def advise_pulse(
        self, model: PulseAdviseRequest, *, domain: str | None = None, sni_hint: str | None = None
    ) -> PulseAdviseResponse:
        return advise(model, domain=domain, sni_hint=sni_hint)

    async def _iran_join_commands(self, panel_url: str | None, iran_token: str) -> tuple[str, str]:
        """Iran primary = domain URL; alt = public IP + --insecure (SNI/TLS filter bypass)."""
        from app.services.hpx_tunnel.manager import resolve_panel_public_ip

        domain_cmd = _build_join_command_github(panel_url, iran_token, "iran")
        ip, _src = await resolve_panel_public_ip(panel_url)
        if ip:
            ip_url = _url_with_host(panel_url, ip)
            return (
                domain_cmd,
                _build_join_command_github(ip_url, iran_token, "iran", insecure=True),
            )
        # No public IP resolved — domain primary; insecure domain as fallback.
        return (
            domain_cmd,
            _build_join_command_github(panel_url, iran_token, "iran", insecure=True),
        )

    async def _issue_join_tokens(
        self, db: AsyncSession, db_pulse: HpxPulse, *, panel_url: str | None
    ) -> tuple[str, str, str, str, str, str, dt]:
        expires_at = dt.now(UTC) + td(hours=JOIN_TOKEN_TTL_HOURS)
        iran_token = _mint_token("hpxpi")
        abroad_token = _mint_token("hpxpa")
        set_join_token(db_pulse, side="iran", token=iran_token, expires_at=expires_at)
        set_join_token(db_pulse, side="abroad", token=abroad_token, expires_at=expires_at)
        db_pulse.iran_agent_key_hash = None
        db_pulse.abroad_agent_key_hash = None
        db_pulse.iran_agent_claimed_at = None
        db_pulse.abroad_agent_claimed_at = None
        db_pulse.iran_agent_host = None
        db_pulse.abroad_agent_host = None
        db_pulse.iran_agent_command = "start"
        db_pulse.abroad_agent_command = "start"
        db_pulse.status = HpxPulseStatus.pending_claim
        db_pulse.message = "Waiting for Iran and abroad agents"
        db_pulse.last_status_change = dt.now(UTC)
        await db.flush()
        iran_cmd, iran_cmd_alt = await self._iran_join_commands(panel_url, iran_token)
        abroad_cmd = _build_join_command_panel(panel_url, abroad_token, "abroad")
        abroad_cmd_alt = _build_join_command_github(panel_url, abroad_token, "abroad")
        return iran_token, iran_cmd, iran_cmd_alt, abroad_token, abroad_cmd, abroad_cmd_alt, expires_at

    async def _rotate_join_tokens_keep_agents(
        self, db: AsyncSession, db_pulse: HpxPulse, *, panel_url: str | None
    ) -> tuple[str, str, str, str, str, str, dt]:
        """Mint fresh join tokens WITHOUT touching agent keys or queued agent commands.

        Connected agents keep authenticating (so they can fetch their `leave` command); once they
        ack the leave their key is dropped and the new join tokens can be claimed.
        """
        expires_at = dt.now(UTC) + td(hours=JOIN_TOKEN_TTL_HOURS)
        iran_token = _mint_token("hpxpi")
        abroad_token = _mint_token("hpxpa")
        set_join_token(db_pulse, side="iran", token=iran_token, expires_at=expires_at)
        set_join_token(db_pulse, side="abroad", token=abroad_token, expires_at=expires_at)
        await db.flush()
        iran_cmd, iran_cmd_alt = await self._iran_join_commands(panel_url, iran_token)
        abroad_cmd = _build_join_command_panel(panel_url, abroad_token, "abroad")
        abroad_cmd_alt = _build_join_command_github(panel_url, abroad_token, "abroad")
        return iran_token, iran_cmd, iran_cmd_alt, abroad_token, abroad_cmd, abroad_cmd_alt, expires_at

    async def _disconnect_and_rotate(
        self,
        db: AsyncSession,
        db_pulse: HpxPulse,
        *,
        panel_url: str | None,
        fields: dict | None = None,
        message: str,
    ) -> tuple[str, str, str, str, str, str, dt]:
        """Kill the running tunnel and hand out new join tokens.

        1. new tunnel token (old tunnel can no longer authenticate)
        2. claimed agents are told to `leave` (keys kept until the leave ack)
        3. join tokens rotated, status back to pending_claim
        """
        tunnel_token = mint_tunnel_token()
        update: dict = dict(fields or {})
        update["token_encrypted"] = await self._encrypt_token(db, tunnel_token)
        if db_pulse.iran_agent_key_hash:
            update["iran_agent_command"] = "leave"
        if db_pulse.abroad_agent_key_hash:
            update["abroad_agent_command"] = "leave"
        update["status"] = HpxPulseStatus.pending_claim
        update["message"] = message
        update["last_status_change"] = dt.now(UTC)
        await update_hpx_pulse(db, db_pulse, update)
        return await self._rotate_join_tokens_keep_agents(db, db_pulse, panel_url=panel_url)

    async def _rewrite_hosts_for_iran_change(
        self,
        db: AsyncSession,
        db_pulse: HpxPulse,
        *,
        old_iran: str,
        old_abroad: str,
        new_iran: str,
    ) -> list[str]:
        """Point Hosts at the new Iran IP (old Iran + old abroad -> new Iran); returns notes."""
        notes: list[str] = []
        hosts = await get_hosts(db)
        my_ports = forward_listen_ports(db_pulse.port_forwards)
        peer_iran_ips: set[str] = set()
        peer_forward_ports: dict[str, set[int]] = {}
        try:
            peers, _ = await get_hpx_pulses(db, offset=0, limit=100)
            peer_iran_ips, peer_forward_ports = merge_peer_forward_ports(peers, exclude_pulse_id=db_pulse.id)
        except Exception as exc:
            logger.debug("pulse edit peer scan skipped: %s", exc)

        targets = {ip for ip in (old_iran, old_abroad) if ip}
        rewritten: list = []
        for db_host in hosts:
            raw = getattr(db_host, "address", None) or []
            addrs = [str(a).strip() for a in raw if str(a).strip()]
            if not targets.intersection(addrs):
                continue
            if host_belongs_to_other_pulse(
                addresses=addrs,
                host_port=getattr(db_host, "port", None),
                my_iran_ip=old_iran,
                my_forward_ports=my_ports,
                peer_iran_ips=peer_iran_ips,
                peer_forward_ports=peer_forward_ports,
            ):
                notes.append(f"Host #{getattr(db_host, 'id', '?')} skipped — belongs to another Pulse")
                continue
            new_addrs = rewrite_host_ip_change(
                addrs,
                old_iran=old_iran,
                old_abroad=old_abroad,
                new_iran=new_iran,
                protected_iran_ips=peer_iran_ips,
            )
            if new_addrs and new_addrs != set(addrs):
                db_host.address = new_addrs
                rewritten.append(db_host)
                notes.append(f"Host #{getattr(db_host, 'id', '?')} address → Iran {new_iran}")
        if rewritten:
            await db.flush()
            try:
                await host_manager.add_hosts(db, rewritten)
            except Exception as exc:
                logger.warning("host_manager refresh after Pulse IP change failed: %s", exc)
        return notes

    async def create_pulse(
        self,
        db: AsyncSession,
        *,
        admin: AdminDetails,
        model: HpxPulseCreate,
        panel_url: str | None = None,
    ) -> HpxPulseActionResponse:
        _ = admin
        duplicates, _ = await get_hpx_pulses(db, offset=0, limit=1, name=model.name)
        if duplicates:
            await self.raise_error(message="Pulse name already exists", code=409)

        model = model.model_copy(
            update={
                "iran_public_ip": model.iran_public_ip.strip(),
                "abroad_public_ip": model.abroad_public_ip.strip(),
                "port_forwards": [str(item).strip() for item in (model.port_forwards or []) if str(item).strip()],
            }
        )

        same_iran_warning = ""
        peers, _ = await get_hpx_pulses(db, offset=0, limit=200)
        conflicts = find_iran_port_conflicts(
            iran_ip=model.iran_public_ip,
            control_port=model.control_port,
            port_forwards=model.port_forwards,
            peers=peers,
        )
        if conflicts:
            await self.raise_error(message=conflicts[0], code=409)
        if model.iran_public_ip:
            for peer in peers:
                if (peer.iran_public_ip or "").strip() == model.iran_public_ip and peer.iran_agent_key_hash:
                    same_iran_warning = (
                        " — same Iran IP already has an active agent; "
                        "each pulse needs its own control port and non-overlapping forward ports, "
                        "or add forwards to the existing pulse"
                    )
                    break

        advise_req = PulseAdviseRequest(
            cpu_cores=model.cpu_cores,
            ram_mb=model.ram_mb,
            udp_reachable=model.udp_reachable,
            packet_loss_pct=model.packet_loss_pct,
            goal=model.goal,
        )
        advice = advise(
            advise_req,
            domain=model.domain,
            sni_hint=model.sni_hint,
            profile_override=model.profile_id,
        )
        meta = profile_meta(advice.recommended_profile_id)
        chosen = next((p for p in advice.profiles if p.profile_id == advice.recommended_profile_id), advice.profiles[0])
        try:
            assert_spoof_direct_only(tunnel_mode=chosen.tunnel_mode, carrier=chosen.carrier)
        except ValueError as exc:
            await self.raise_error(message=str(exc), code=422)

        spoof_cfg = None
        if (chosen.carrier or "").lower() == "spoof":
            if model.spoof_config is not None:
                spoof_cfg = model.spoof_config.model_dump(mode="json")
            else:
                spoof_cfg = default_spoof_config(meta["profile_id"])

        tunnel_token = mint_tunnel_token()
        token_encrypted = await self._encrypt_token(db, tunnel_token)

        try:
            db_pulse = await create_hpx_pulse(
                db,
                model=model,
                token_encrypted=token_encrypted,
                profile_id=meta["profile_id"],
                tunnel_mode=chosen.tunnel_mode,
                carrier=chosen.carrier,
                preset=chosen.preset,
                advice_json=advice.model_dump(mode="json"),
                spoof_config=spoof_cfg,
            )
            resolved_panel = await self._panel_url(panel_url)
            iran_t, iran_c, iran_c_alt, abroad_t, abroad_c, abroad_c_alt, exp = await self._issue_join_tokens(
                db, db_pulse, panel_url=resolved_panel
            )
            await db.commit()
        except IntegrityError:
            await db.rollback()
            await self.raise_error(message="Pulse name already exists", code=409)

        return HpxPulseActionResponse(
            pulse=_to_response(db_pulse),
            message="Pulse created — run join commands on Iran and abroad servers" + same_iran_warning,
            iran_join_token=iran_t,
            iran_join_command=iran_c,
            iran_join_command_alt=iran_c_alt,
            abroad_join_token=abroad_t,
            abroad_join_command=abroad_c,
            abroad_join_command_alt=abroad_c_alt,
            iran_join_expires_at=exp,
            abroad_join_expires_at=exp,
        )

    async def list_pulses(
        self,
        db: AsyncSession,
        *,
        admin: AdminDetails,
        offset: int = 0,
        limit: int = 50,
        name: str | None = None,
    ) -> HpxPulsesResponse:
        _ = admin
        await _reap_pending_deletes(db)
        rows, total = await get_hpx_pulses(db, offset=offset, limit=limit, name=name)
        refreshed: list[HpxPulse] = []
        dirty = False
        for row in rows:
            before = (_path_ping_payload(row) or {}).get("status")
            next_row = await _persist_expired_path_ping(db, row)
            after = (_path_ping_payload(next_row) or {}).get("status")
            if before != after:
                dirty = True
            refreshed.append(next_row)
        if dirty:
            await db.commit()
        return HpxPulsesResponse(pulses=[_to_response(r) for r in refreshed], total=total)

    async def get_pulse(self, db: AsyncSession, *, admin: AdminDetails, pulse_id: int) -> HpxPulseResponse:
        _ = admin
        db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
        if db_pulse is None:
            await self.raise_error(message="Pulse not found", code=404)
        before = (_path_ping_payload(db_pulse) or {}).get("status")
        db_pulse = await _persist_expired_path_ping(db, db_pulse)
        after = (_path_ping_payload(db_pulse) or {}).get("status")
        if before != after:
            await db.commit()
        return _to_response(db_pulse)

    async def delete_pulse(self, db: AsyncSession, *, admin: AdminDetails, pulse_id: int) -> HpxPulseActionResponse:
        _ = admin
        db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
        if db_pulse is None:
            await self.raise_error(message="Pulse not found", code=404)
        resp = _to_response(db_pulse)
        has_agents = bool(db_pulse.iran_agent_key_hash or db_pulse.abroad_agent_key_hash)
        # Soft-delete first so agents can still auth and receive `leave` (hard-delete was wiping
        # keys immediately → crash-loop units with missing toml on the host).
        await update_hpx_pulse(
            db,
            db_pulse,
            {
                "iran_agent_command": "leave" if db_pulse.iran_agent_key_hash else None,
                "abroad_agent_command": "leave" if db_pulse.abroad_agent_key_hash else None,
                "status": HpxPulseStatus.stopped,
                "enabled": False,
                "message": f"{PENDING_DELETE_MARKER} agents uninstalling",
                "last_status_change": dt.now(UTC),
            },
        )
        await db.commit()
        if not has_agents:
            db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
            if db_pulse is not None:
                await delete_hpx_pulse(db, db_pulse)
                await db.commit()
            return HpxPulseActionResponse(pulse=resp, message="Pulse deleted from panel")
        return HpxPulseActionResponse(
            pulse=resp,
            message="Delete queued — agents will uninstall within ~30s (orphan units auto-purged)",
        )

    async def regenerate_tokens(
        self, db: AsyncSession, *, admin: AdminDetails, pulse_id: int, panel_url: str | None
    ) -> HpxPulseActionResponse:
        _ = admin
        db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
        if db_pulse is None:
            await self.raise_error(message="Pulse not found", code=404)
        resolved_panel = await self._panel_url(panel_url)
        has_agents = bool(db_pulse.iran_agent_key_hash or db_pulse.abroad_agent_key_hash)
        if has_agents:
            # Keep agent keys until they ack `leave` (otherwise the old tunnel keeps running with
            # keys the panel no longer knows). A new tunnel token also kills the old tunnel.
            iran_t, iran_c, iran_c_alt, abroad_t, abroad_c, abroad_c_alt, exp = await self._disconnect_and_rotate(
                db, db_pulse, panel_url=resolved_panel, message=REGENERATE_MESSAGE
            )
            message = REGENERATE_MESSAGE
        else:
            db_pulse.token_encrypted = await self._encrypt_token(db, mint_tunnel_token())
            iran_t, iran_c, iran_c_alt, abroad_t, abroad_c, abroad_c_alt, exp = await self._issue_join_tokens(
                db, db_pulse, panel_url=resolved_panel
            )
            message = "Join tokens regenerated"
        # Guarantee both sides ship a command that embeds the fresh token (no silent blanks).
        for side_name, token, primary, alt in (
            ("Iran", iran_t, iran_c, iran_c_alt),
            ("Abroad", abroad_t, abroad_c, abroad_c_alt),
        ):
            if not token or token not in (primary or "") or token not in (alt or ""):
                await self.raise_error(
                    message=f"{side_name} join token/command incomplete — regenerate again",
                    code=500,
                )
        await db.commit()
        return HpxPulseActionResponse(
            pulse=_to_response(db_pulse),
            iran_join_token=iran_t,
            iran_join_command=iran_c,
            iran_join_command_alt=iran_c_alt,
            abroad_join_token=abroad_t,
            abroad_join_command=abroad_c,
            abroad_join_command_alt=abroad_c_alt,
            iran_join_expires_at=exp,
            abroad_join_expires_at=exp,
            message=message,
        )

    async def sync_pulse(self, db: AsyncSession, *, admin: AdminDetails, pulse_id: int) -> HpxPulseActionResponse:
        _ = admin
        db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
        if db_pulse is None:
            await self.raise_error(message="Pulse not found", code=404)
        if not db_pulse.iran_agent_key_hash and not db_pulse.abroad_agent_key_hash:
            await self.raise_error(message="No agents connected — run join commands first", code=400)

        update: dict = {
            "message": "Sync requested — agents will refresh tunnel config",
            "last_status_change": dt.now(UTC),
        }
        if _can_queue_command(db_pulse, "iran", incoming="restart"):
            update["iran_agent_command"] = "restart"
        if _can_queue_command(db_pulse, "abroad", incoming="restart"):
            update["abroad_agent_command"] = "restart"
        if "iran_agent_command" not in update and "abroad_agent_command" not in update:
            update["message"] = (
                "Sync deferred — agent is busy (leave or speed test in progress). Try again shortly."
            )
        db_pulse = await update_hpx_pulse(db, db_pulse, update)
        await db.commit()
        return HpxPulseActionResponse(
            pulse=_to_response(db_pulse),
            message=update.get("message") or "Sync queued for connected agents",
        )

    async def diagnose_pulse(
        self,
        db: AsyncSession,
        *,
        admin: AdminDetails,
        pulse_id: int,
        apply_fix: bool = False,
    ) -> HpxPulseDiagnoseResponse:
        """Read-only diagnose (default) or panel+agent autofix when apply_fix=True."""
        _ = admin
        db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
        if db_pulse is None:
            await self.raise_error(message="Pulse not found", code=404)

        fix_notes: list[str] = []
        hosts = await get_hosts(db)
        hits = scan_hosts_for_pulse(
            hosts,
            iran_ip=db_pulse.iran_public_ip,
            abroad_ip=db_pulse.abroad_public_ip,
        )

        if apply_fix:
            rewritten: list = []
            iran_ip = (db_pulse.iran_public_ip or "").strip()
            abroad_ip = (db_pulse.abroad_public_ip or "").strip()
            my_ports = forward_listen_ports(db_pulse.port_forwards)
            peer_iran_ips: set[str] = set()
            peer_forward_ports: dict[str, set[int]] = {}
            try:
                peers, _ = await get_hpx_pulses(db, offset=0, limit=100)
                peer_iran_ips, peer_forward_ports = merge_peer_forward_ports(peers, exclude_pulse_id=db_pulse.id)
            except Exception as exc:
                logger.debug("diagnose peer pulse scan skipped: %s", exc)

            if iran_ip and abroad_ip:
                for hit in hits:
                    if hit.issue not in {"abroad_ip", "mixed"}:
                        continue
                    if host_belongs_to_other_pulse(
                        addresses=hit.addresses,
                        host_port=hit.port,
                        my_iran_ip=iran_ip,
                        my_forward_ports=my_ports,
                        peer_iran_ips=peer_iran_ips,
                        peer_forward_ports=peer_forward_ports,
                    ):
                        fix_notes.append(
                            f"Host #{hit.host_id} «{hit.remark}» skipped — belongs to another Pulse "
                            f"(port/Iran IP); not rewritten to {iran_ip}"
                        )
                        continue
                    if my_ports and hit.port and hit.port not in my_ports:
                        fix_notes.append(
                            f"Host #{hit.host_id} «{hit.remark}» skipped — port {hit.port} "
                            f"not in this Pulse forwards {sorted(my_ports)}"
                        )
                        continue
                    db_host = next((h for h in hosts if getattr(h, "id", None) == hit.host_id), None)
                    if db_host is None:
                        continue
                    new_addrs = rewrite_host_addresses_to_iran(
                        db_host.address,
                        abroad_ip=abroad_ip,
                        iran_ip=iran_ip,
                        protected_iran_ips=peer_iran_ips,
                    )
                    if new_addrs and new_addrs != set(db_host.address or set()):
                        db_host.address = new_addrs
                        rewritten.append(db_host)
                        fix_notes.append(f"Host #{hit.host_id} «{hit.remark}» address → Iran {iran_ip}")
                if rewritten:
                    await db.flush()
                    try:
                        await host_manager.add_hosts(db, rewritten)
                    except Exception as exc:
                        logger.warning("host_manager refresh after Pulse diagnose autofix failed: %s", exc)

            hosts = await get_hosts(db)
            hits = scan_hosts_for_pulse(
                hosts,
                iran_ip=db_pulse.iran_public_ip,
                abroad_ip=db_pulse.abroad_public_ip,
            )

        update: dict = {"last_health_check": dt.now(UTC)}
        agent_cmd = "diagnose-fix" if apply_fix else "diagnose"
        if apply_fix:
            extreme_id = should_autofix_tcp_extreme(db_pulse)
            if extreme_id:
                update.update(extreme_profile_update(extreme_id))
                fix_notes.append(f"profile → {extreme_id} (TCP Extreme mss=1000)")

        probe_queued = False
        if _can_queue_command(db_pulse, "iran", incoming=agent_cmd):
            update["iran_agent_command"] = agent_cmd
            probe_queued = True
        if _can_queue_command(db_pulse, "abroad", incoming=agent_cmd):
            update["abroad_agent_command"] = agent_cmd
            probe_queued = True
        if apply_fix and fix_notes:
            update["message"] = "TCP autofix: " + "; ".join(fix_notes[:4])
            update["last_status_change"] = dt.now(UTC)

        db_pulse = await update_hpx_pulse(db, db_pulse, update)
        await db.commit()

        checks = diagnose_pulse_record(db_pulse)
        checks.extend(checks_from_linked_hosts(hits))
        if apply_fix and fix_notes:
            checks.insert(
                0,
                PulseDiagCheck(
                    f"Pulse: {db_pulse.name}",
                    "Autofix applied",
                    "info",
                    "; ".join(fix_notes),
                    "Agents Sync new TOML + deep TCP probes on next poll (~5–15s)",
                ),
            )
        summary = diagnose_summary(checks)

        hint = None
        if probe_queued:
            if apply_fix:
                hint = (
                    "TCP-reverse agent: Host rewrite + TCP Extreme (if needed) + Sync + "
                    "firewall/TCPMSS/orphan/Xray autofix + TLS-via-Iran probe queued. "
                    "Wait ~20s then Run Diagnose again for the fresh report"
                )
            else:
                hint = (
                    "Deep TCP/TLS probes queued on connected agents (read-only — no panel or agent autofix). "
                    "Wait ~15–20s then Run Diagnose again for updated agent report"
                )
        elif apply_fix and fix_notes:
            hint = "Panel autofix applied (no agents joined yet — Tokens → join Iran & abroad)"
        return HpxPulseDiagnoseResponse(
            pulse_id=db_pulse.id,
            name=db_pulse.name,
            engine_pin=engine_version(),
            diag_report=db_pulse.diag_report if isinstance(db_pulse.diag_report, dict) else None,
            probe_queued=probe_queued,
            hint=hint,
            **summary,
        )

    async def fix_pulse(self, db: AsyncSession, *, admin: AdminDetails, pulse_id: int) -> HpxPulseDiagnoseResponse:
        """Panel Host rewrite + TCP Extreme + agent diagnose-fix (autofix path)."""
        return await self.diagnose_pulse(db, admin=admin, pulse_id=pulse_id, apply_fix=True)

    async def path_ping(
        self,
        db: AsyncSession,
        *,
        admin: AdminDetails,
        pulse_id: int,
        model: HpxPulsePathPingRequest,
    ) -> HpxPulsePathPingResponse:
        """Queue abroad→Iran TCP/UDP multi-sample path ping (agent runs, panel polls path_ping)."""
        _ = admin
        db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
        if db_pulse is None:
            await self.raise_error(message="Pulse not found", code=404)

        target = model.target
        mode = str(getattr(db_pulse, "tunnel_mode", "") or "")
        # Raw TCP to the reverse/stealth control port can tear down the live session
        # (engine accepts the probe as a peer, then the probe closes → control reset).
        coerced = False
        if target == "control" and mode.startswith("reverse"):
            target = "forward"
            coerced = True

        port: int | None = db_pulse.control_port
        if target == "forward":
            forwards = db_pulse.port_forwards or []
            if forwards:
                left = str(forwards[0]).split("=", 1)[0].strip()
                port = int(left) if left.isdigit() else port
            else:
                port = 443

        # Compact command stays ≤16 chars for panels that have not widened agent_command yet.
        # Agent accepts both `pp:*` and legacy `path-ping:*`.
        proto_s = "t" if model.proto == "tcp" else "u"
        target_s = "c" if target == "control" else "f"
        cmd = f"pp:{proto_s}:{model.count}:{target_s}"
        existing = db_pulse.diag_report if isinstance(db_pulse.diag_report, dict) else {}
        pending = {
            "status": "queued",
            "proto": model.proto,
            "count": model.count,
            "target": target,
            "port": port,
            "from": "abroad",
            "to": db_pulse.iran_public_ip,
            "ts": int(dt.now(UTC).timestamp()),
            "replies": [],
        }
        if coerced:
            pending["coerced_from"] = "control"
            pending["coerce_reason"] = "reverse control probe unsafe"
        update: dict = {
            "last_health_check": dt.now(UTC),
            "diag_report": {**existing, "path_ping": pending},
            "message": f"Path ping queued ({model.proto.upper()} ×{model.count} → Iran {target})",
        }
        queued = False
        if db_pulse.abroad_agent_key_hash and _can_queue_command(db_pulse, "abroad", incoming=cmd):
            update["abroad_agent_command"] = cmd
            queued = True
        elif db_pulse.iran_agent_key_hash and _can_queue_command(db_pulse, "iran", incoming=cmd):
            # Fallback: Iran probes itself (less useful) — prefer abroad.
            update["iran_agent_command"] = cmd
            pending["from"] = "iran"
            update["diag_report"] = {**existing, "path_ping": pending}
            queued = True

        if not queued:
            # Don't leave a permanent "queued" spinner when the agent cannot take the command.
            pending["status"] = "error"
            pending["detail"] = (
                "Agent busy (leave pending) or not joined — finish Tokens/rejoin, then retry"
                if (db_pulse.abroad_agent_key_hash or db_pulse.iran_agent_key_hash)
                else "No agents joined — Tokens → join abroad (preferred) then Path Ping again"
            )
            update["diag_report"] = {**existing, "path_ping": pending}
            update["message"] = pending["detail"]

        db_pulse = await update_hpx_pulse(db, db_pulse, update)
        await db.commit()
        hint = None
        if queued and coerced:
            hint = (
                "Reverse/stealth: Control probe skipped (it can reset the tunnel). "
                "Sampling Forward (user path) instead — results in ~5–15s"
            )
        elif queued:
            hint = "Abroad agent will sample Iran path in ~5–15s — keep this panel open"
        else:
            hint = pending.get("detail") or "Could not queue path ping"
        return HpxPulsePathPingResponse(
            pulse_id=db_pulse.id,
            name=db_pulse.name,
            queued=queued,
            proto=model.proto,
            count=model.count,
            target=target,
            port=port,
            hint=hint,
            path_ping=pending if queued else None,
        )

    async def update_pulse(
        self,
        db: AsyncSession,
        *,
        admin: AdminDetails,
        pulse_id: int,
        model: HpxPulseUpdate,
        panel_url: str | None = None,
    ) -> HpxPulseActionResponse:
        _ = admin
        db_pulse = await get_hpx_pulse_by_id(db, pulse_id)
        if db_pulse is None:
            await self.raise_error(message="Pulse not found", code=404)

        if model.name and model.name != db_pulse.name:
            duplicates, _ = await get_hpx_pulses(db, offset=0, limit=1, name=model.name)
            if any(item.id != db_pulse.id for item in duplicates):
                await self.raise_error(message="Pulse name already exists", code=409)

        update_data = model.model_dump(exclude_unset=True)
        # An explicit null must never blank a required column (e.g. profile_id / IPs).
        for key in [k for k, v in update_data.items() if v is None and k in _NON_NULLABLE_UPDATE_KEYS]:
            del update_data[key]
        for key in ("iran_public_ip", "abroad_public_ip"):
            if isinstance(update_data.get(key), str):
                update_data[key] = update_data[key].strip()
        if "port_forwards" in update_data and isinstance(update_data["port_forwards"], list):
            update_data["port_forwards"] = [
                str(item).strip() for item in update_data["port_forwards"] if str(item).strip()
            ]
        if not update_data:
            await self.raise_error(message="No fields to update", code=422)

        if "auto_restart_interval_minutes" in update_data:
            interval = update_data["auto_restart_interval_minutes"]
            update_data["auto_restart_interval_minutes"] = interval if interval and interval > 0 else None

        if model.profile_id is not None:
            meta = profile_meta(model.profile_id)
            update_data["profile_id"] = meta["profile_id"]
            update_data["tunnel_mode"] = meta["tunnel_mode"]
            update_data["carrier"] = meta.get("carrier")
            update_data["preset"] = meta["preset"]
            if (meta.get("carrier") or "").lower() == "spoof" and "spoof_config" not in update_data:
                if not db_pulse.spoof_config:
                    update_data["spoof_config"] = default_spoof_config(meta["profile_id"])
            elif (meta.get("carrier") or "").lower() != "spoof":
                update_data["spoof_config"] = None

        if "spoof_config" in update_data and isinstance(update_data["spoof_config"], PulseSpoofConfig):
            update_data["spoof_config"] = update_data["spoof_config"].model_dump(mode="json")

        final_mode = update_data.get("tunnel_mode", db_pulse.tunnel_mode)
        final_carrier = update_data.get("carrier", db_pulse.carrier)
        try:
            assert_spoof_direct_only(tunnel_mode=str(final_mode or ""), carrier=final_carrier)
        except ValueError as exc:
            await self.raise_error(message=str(exc), code=422)

        final_iran = update_data.get("iran_public_ip", db_pulse.iran_public_ip)
        final_control = update_data.get("control_port", db_pulse.control_port)
        final_forwards = update_data.get("port_forwards", db_pulse.port_forwards)
        if any(k in update_data for k in ("iran_public_ip", "control_port", "port_forwards")):
            peers, _ = await get_hpx_pulses(db, offset=0, limit=200)
            conflicts = find_iran_port_conflicts(
                iran_ip=final_iran,
                control_port=final_control,
                port_forwards=final_forwards,
                peers=peers,
                exclude_pulse_id=db_pulse.id,
            )
            if conflicts:
                await self.raise_error(message=conflicts[0], code=409)

        if model.goal is not None:
            advise_req = PulseAdviseRequest(goal=model.goal, cpu_cores=1, ram_mb=1024)
            advice = advise(
                advise_req,
                domain=update_data.get("domain", db_pulse.domain),
                sni_hint=update_data.get("sni_hint", db_pulse.sni_hint),
                profile_override=update_data.get("profile_id", db_pulse.profile_id),
            )
            update_data["advice_json"] = advice.model_dump(mode="json")
            if model.profile_id is None:
                chosen = next(
                    (p for p in advice.profiles if p.profile_id == advice.recommended_profile_id), advice.profiles[0]
                )
                update_data["profile_id"] = chosen.profile_id
                update_data["tunnel_mode"] = chosen.tunnel_mode
                update_data["carrier"] = chosen.carrier
                update_data["preset"] = chosen.preset

        # Interval-only changes should not force an immediate agent restart.
        soft_keys = {
            "auto_restart_interval_minutes",
            "note",
            "enabled",
            "auto_heal_enabled",
            "backup_pulse_id",
            "auto_failover",
            "auto_failback",
            "priority",
        }
        hard_changed = _changed_hard_keys(db_pulse, update_data)
        if hard_changed:
            return await self._apply_hard_update(
                db, db_pulse, update_data, hard_changed=hard_changed, panel_url=panel_url
            )

        # The wizard echoes every field on each save; only fields that really changed count.
        # advice_json is recomputed whenever `goal` is sent, so it never decides on its own.
        changed_keys = {
            key
            for key, value in update_data.items()
            if key != "advice_json" and getattr(db_pulse, key, None) != value
        }
        needs_agent_restart = bool(changed_keys - soft_keys)
        if needs_agent_restart:
            if _can_queue_command(db_pulse, "iran", incoming="restart"):
                update_data.setdefault("iran_agent_command", "restart")
            if _can_queue_command(db_pulse, "abroad", incoming="restart"):
                update_data.setdefault("abroad_agent_command", "restart")
            update_data.setdefault("message", "Config updated — agents syncing")
            update_data["last_status_change"] = dt.now(UTC)
        elif "auto_restart_interval_minutes" in update_data:
            interval = update_data["auto_restart_interval_minutes"]
            update_data.setdefault(
                "message",
                f"Auto-restart every {interval} min" if interval else "Auto-restart disabled",
            )

        db_pulse = await update_hpx_pulse(db, db_pulse, update_data)
        await db.commit()
        return HpxPulseActionResponse(pulse=_to_response(db_pulse), message="Pulse updated")

    async def _apply_hard_update(
        self,
        db: AsyncSession,
        db_pulse: HpxPulse,
        update_data: dict,
        *,
        hard_changed: set[str],
        panel_url: str | None,
    ) -> HpxPulseActionResponse:
        """Persist a tunnel-affecting edit, disconnect agents and issue new join tokens."""
        old_iran = (db_pulse.iran_public_ip or "").strip()
        old_abroad = (db_pulse.abroad_public_ip or "").strip()
        fields = dict(update_data)
        for key in ("iran_public_ip", "abroad_public_ip"):
            if isinstance(fields.get(key), str):
                fields[key] = fields[key].strip()
        resolved_panel = await self._panel_url(panel_url)
        iran_t, iran_c, iran_c_alt, abroad_t, abroad_c, abroad_c_alt, exp = await self._disconnect_and_rotate(
            db,
            db_pulse,
            panel_url=resolved_panel,
            fields=fields,
            message=HARD_CHANGE_MESSAGE,
        )

        host_notes: list[str] = []
        new_iran = (db_pulse.iran_public_ip or "").strip()
        if "iran_public_ip" in hard_changed and new_iran and new_iran != old_iran:
            host_notes = await self._rewrite_hosts_for_iran_change(
                db, db_pulse, old_iran=old_iran, old_abroad=old_abroad, new_iran=new_iran
            )
        await db.commit()

        message = HARD_CHANGE_MESSAGE
        if host_notes:
            message += f" ({len([n for n in host_notes if 'skipped' not in n])} host(s) re-pointed to {new_iran})"
        return HpxPulseActionResponse(
            pulse=_to_response(db_pulse),
            message=message,
            iran_join_token=iran_t,
            iran_join_command=iran_c,
            iran_join_command_alt=iran_c_alt,
            abroad_join_token=abroad_t,
            abroad_join_command=abroad_c,
            abroad_join_command_alt=abroad_c_alt,
            iran_join_expires_at=exp,
            abroad_join_expires_at=exp,
        )

    async def claim_agent(
        self, db: AsyncSession, *, model: HpxPulseAgentClaimRequest, panel_url: str | None = None
    ) -> HpxPulseAgentBootstrap:
        side = model.side
        token_hash = hash_api_key(model.join_token)
        db_pulse = await get_hpx_pulse_by_join_token_hash(db, token_hash, side)
        if db_pulse is None:
            await self.raise_error(
                message="Invalid or unknown join token — regenerate tokens in the panel and paste the new command",
                code=401,
            )

        exp = db_pulse.iran_join_token_expires_at if side == "iran" else db_pulse.abroad_join_token_expires_at
        if exp and exp < dt.now(UTC):
            await self.raise_error(
                message="Join token expired — open the pulse in the panel and generate fresh join tokens",
                code=401,
            )

        agent_key = _mint_token("hpxpa" if side == "abroad" else "hpxpi")
        token = await self._decrypt_token(db, db_pulse)
        toml = render_for_side(side, db_pulse, token)
        cfg_hash = _config_hash(toml, side, db_pulse.id)

        update: dict = {
            "message": f"{side} agent claimed",
            "last_status_change": dt.now(UTC),
        }
        if side == "iran":
            update.update(
                {
                    "iran_join_token_hash": None,
                    "iran_join_token_expires_at": None,
                    "iran_agent_key_hash": hash_api_key(agent_key),
                    "iran_agent_claimed_at": dt.now(UTC),
                    "iran_agent_last_seen": dt.now(UTC),
                    "iran_agent_host": model.host,
                    "iran_agent_command": "start",
                }
            )
        else:
            update.update(
                {
                    "abroad_join_token_hash": None,
                    "abroad_join_token_expires_at": None,
                    "abroad_agent_key_hash": hash_api_key(agent_key),
                    "abroad_agent_claimed_at": dt.now(UTC),
                    "abroad_agent_last_seen": dt.now(UTC),
                    "abroad_agent_host": model.host,
                    "abroad_agent_command": "start",
                }
            )

        db_pulse = await update_hpx_pulse(db, db_pulse, update)
        both = bool(db_pulse.iran_agent_key_hash) and bool(db_pulse.abroad_agent_key_hash)
        if both:
            db_pulse = await update_hpx_pulse(
                db,
                db_pulse,
                {"status": HpxPulseStatus.starting, "message": "Both HPX agents connected — starting tunnel"},
            )
        else:
            db_pulse = await update_hpx_pulse(
                db,
                db_pulse,
                {"status": HpxPulseStatus.partial, "message": f"{side} HPX agent connected — waiting for other side"},
            )
        await db.commit()

        resolved_panel = await self._panel_url(panel_url)
        primary, fallback = await _panel_urls_for_agents(resolved_panel)
        return HpxPulseAgentBootstrap(
            pulse_id=db_pulse.id,
            name=db_pulse.name,
            side=side,
            agent_key=agent_key,
            tunnel_toml=toml,
            config_hash=cfg_hash,
            control_port=db_pulse.control_port,
            abroad_public_ip=db_pulse.abroad_public_ip,
            iran_public_ip=db_pulse.iran_public_ip,
            tunnel_mode=db_pulse.tunnel_mode,
            port_forwards=db_pulse.port_forwards or [],
            agent_assets_base=agent_assets_base(resolved_panel),
            panel_url=primary,
            panel_url_fallback=fallback,
        )

    async def _pulse_from_agent_key(self, db: AsyncSession, agent_key: str, side: str) -> HpxPulse:
        db_pulse = await get_hpx_pulse_by_agent_key_hash(db, hash_api_key(agent_key), side)
        if db_pulse is None:
            await self.raise_error(message="Invalid agent key", code=401)
        return db_pulse

    async def _agent_config(
        self,
        db_pulse: HpxPulse,
        side: str,
        token: str,
        *,
        panel_url: str | None = None,
    ) -> HpxPulseAgentConfigResponse:
        toml = render_for_side(side, db_pulse, token)
        primary, fallback = await _panel_urls_for_agents(await self._panel_url(panel_url))
        return HpxPulseAgentConfigResponse(
            pulse_id=db_pulse.id,
            name=db_pulse.name,
            side=side,
            tunnel_toml=toml,
            config_hash=_config_hash(toml, side, db_pulse.id),
            desired_status=_desired_status(db_pulse),
            agent_command=db_pulse.iran_agent_command if side == "iran" else db_pulse.abroad_agent_command,
            enabled=db_pulse.enabled,
            tunnel_mode=db_pulse.tunnel_mode,
            control_port=db_pulse.control_port,
            iran_public_ip=db_pulse.iran_public_ip,
            abroad_public_ip=db_pulse.abroad_public_ip,
            port_forwards=db_pulse.port_forwards or [],
            panel_url=primary,
            panel_url_fallback=fallback,
        )

    async def get_agent_config(self, db: AsyncSession, *, agent_key: str, side: str) -> HpxPulseAgentConfigResponse:
        db_pulse = await self._pulse_from_agent_key(db, agent_key, side)
        token = await self._decrypt_token(db, db_pulse)
        seen_key = "iran_agent_last_seen" if side == "iran" else "abroad_agent_last_seen"
        await update_hpx_pulse(db, db_pulse, {seen_key: dt.now(UTC)})
        await db.commit()
        return await self._agent_config(db_pulse, side, token)

    async def get_usage_share(
        self, db: AsyncSession, *, admin: AdminDetails, query: PulseUsageShareQuery
    ) -> PulseUsageShareResponse:
        del admin  # permission gated at router; all pulses are panel-scoped
        start, end = default_usage_window(start=query.start, end=query.end)
        rows = await get_hpx_pulse_usage_by_pulse(db, start, end)
        return build_pulse_usage_share(rows, start=start, end=end)

    async def agent_heartbeat(
        self, db: AsyncSession, *, agent_key: str, side: str, model: HpxPulseAgentHeartbeatRequest
    ) -> HpxPulseAgentConfigResponse:
        db_pulse = await self._pulse_from_agent_key(db, agent_key, side)
        token = await self._decrypt_token(db, db_pulse)
        now = dt.now(UTC)
        prefix = "iran" if side == "iran" else "abroad"
        update_data = {
            f"{prefix}_agent_last_seen": now,
            f"{prefix}_agent_host": model.host or getattr(db_pulse, f"{prefix}_agent_host"),
        }
        if model.message is not None:
            update_data["message"] = model.message
        # Only write latency when measured — null must not wipe a good reading from the other side.
        if model.latency_ms is not None:
            update_data["latency_ms"] = model.latency_ms
        if model.packet_loss_pct is not None:
            update_data["packet_loss_pct"] = model.packet_loss_pct
        if (
            model.iface_rx_bytes is not None
            and model.iface_tx_bytes is not None
            and should_accept_traffic_side(
                side=side,
                abroad_last_seen=db_pulse.abroad_agent_last_seen,
                now=now,
            )
        ):
            delta = compute_counter_delta(
                current_rx=model.iface_rx_bytes,
                current_tx=model.iface_tx_bytes,
                last_rx=db_pulse.last_iface_rx,
                last_tx=db_pulse.last_iface_tx,
                same_side=(db_pulse.last_traffic_side == side),
            )
            if delta.uplink or delta.downlink:
                update_data["bytes_up"] = int(db_pulse.bytes_up or 0) + delta.uplink
                update_data["bytes_down"] = int(db_pulse.bytes_down or 0) + delta.downlink
                await upsert_hpx_pulse_usage_sample(
                    db,
                    pulse_id=db_pulse.id,
                    bucket_at=floor_sample_bucket(now),
                    uplink=delta.uplink,
                    downlink=delta.downlink,
                )
            update_data["last_iface_rx"] = int(model.iface_rx_bytes)
            update_data["last_iface_tx"] = int(model.iface_tx_bytes)
            update_data["last_traffic_side"] = side
        if model.diag is not None:
            incoming = dict(model.diag)
            incoming.setdefault("side", side)
            existing = db_pulse.diag_report if isinstance(db_pulse.diag_report, dict) else {}
            sides = dict(existing.get("sides") or {})
            # Preserve flat legacy single-side reports under sides.<side>.
            if "sides" not in existing and existing.get("side"):
                sides[str(existing["side"])] = {k: v for k, v in existing.items() if k != "sides"}
            sides[side] = incoming
            merged = {
                "ts": incoming.get("ts"),
                "sides": sides,
            }
            # Preserve / refresh top-level path_ping from agent samples.
            path_ping = incoming.get("path_ping")
            if isinstance(path_ping, dict):
                merged["path_ping"] = path_ping
                # If results arrived but ack was lost, clear the leftover pp:* so Sync works.
                if path_ping.get("status") in {"done", "error"}:
                    if side == "abroad" and _command_kind(db_pulse.abroad_agent_command) == "path_ping":
                        update_data["abroad_agent_command"] = None
                    if side == "iran" and _command_kind(db_pulse.iran_agent_command) == "path_ping":
                        update_data["iran_agent_command"] = None
            elif isinstance(existing.get("path_ping"), dict):
                merged["path_ping"] = existing["path_ping"]
            update_data["diag_report"] = merged
            verdict = incoming.get("verdict") if isinstance(incoming.get("verdict"), dict) else None
            if verdict and verdict.get("summary") and model.message is None:
                update_data["message"] = str(verdict["summary"])[:240]
        # While a `leave` is queued (config changed / tokens regenerated) the old tunnel must not
        # flip the pulse back to running; it is about to disconnect.
        if _is_leaving(db_pulse):
            update_data.pop("message", None)
        elif db_pulse.iran_agent_key_hash and db_pulse.abroad_agent_key_hash:
            if model.forward_ok is False:
                update_data["status"] = HpxPulseStatus.unhealthy
                update_data["message"] = model.message or (
                    "Tunnel control is up but forwarded port is not reachable — "
                    "open Iran firewall for 443 and ensure Xray listens on abroad 127.0.0.1:443"
                )
            elif model.status in {HpxPulseStatus.running.value, "running"} and (model.tunnel_running or model.iface_up):
                update_data["status"] = HpxPulseStatus.running
                if model.message is None and "message" not in update_data:
                    update_data["message"] = "HPX tunnel active"
            elif db_pulse.status in {HpxPulseStatus.starting, HpxPulseStatus.partial}:
                update_data["status"] = HpxPulseStatus.starting
                update_data["message"] = f"{side} agent online — waiting for tunnel link"
        db_pulse = await update_hpx_pulse(db, db_pulse, update_data)
        await db.commit()
        return await self._agent_config(db_pulse, side, token)

    async def agent_ack(self, db: AsyncSession, *, agent_key: str, side: str, model: HpxPulseAgentAckRequest) -> None:
        db_pulse = await self._pulse_from_agent_key(db, agent_key, side)
        prefix = "iran" if side == "iran" else "abroad"
        cmd = (model.command or "").strip().lower()
        update: dict = {
            f"{prefix}_agent_command": None,
            "message": model.message or f"{side} ack: {model.status}",
        }
        # After leave/uninstall, drop this side's agent key so soft-delete can reap.
        if cmd in {"leave", "uninstall"} or cmd.startswith("leave"):
            update[f"{prefix}_agent_key_hash"] = None
            update[f"{prefix}_agent_host"] = None
            update[f"{prefix}_agent_last_seen"] = None
            if _is_pending_delete(db_pulse):
                update["message"] = f"{PENDING_DELETE_MARKER} {side} left"
        await update_hpx_pulse(db, db_pulse, update)
        await db.commit()
        await _reap_pending_deletes(db)
