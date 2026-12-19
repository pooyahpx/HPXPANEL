"""Shared-Iran port uniqueness and peer-port merge helpers."""

import pytest

from app.services.hpx_pulse.port_guard import find_iran_port_conflicts, merge_peer_forward_ports


class _Peer:
    def __init__(self, id, name, iran_public_ip, control_port, port_forwards):
        self.id = id
        self.name = name
        self.iran_public_ip = iran_public_ip
        self.control_port = control_port
        self.port_forwards = port_forwards


def test_no_conflict_when_ports_differ():
    peers = [_Peer(1, "a", "1.1.1.1", 50001, ["2082=127.0.0.1:2082"])]
    assert (
        find_iran_port_conflicts(
            iran_ip="1.1.1.1",
            control_port=50002,
            port_forwards=["443=127.0.0.1:443"],
            peers=peers,
        )
        == []
    )


def test_control_port_conflict():
    peers = [_Peer(1, "dadadshmjadid", "1.1.1.1", 57051, ["2082=127.0.0.1:2082"])]
    msgs = find_iran_port_conflicts(
        iran_ip="1.1.1.1",
        control_port=57051,
        port_forwards=["443=127.0.0.1:443"],
        peers=peers,
    )
    assert msgs and "57051" in msgs[0]
    assert "dadadshmjadid" in msgs[0]


def test_forward_port_conflict():
    peers = [_Peer(1, "other", "1.1.1.1", 50001, ["2082=127.0.0.1:2082"])]
    msgs = find_iran_port_conflicts(
        iran_ip="1.1.1.1",
        control_port=50002,
        port_forwards=["2082=127.0.0.1:2082"],
        peers=peers,
    )
    assert msgs and "2082" in msgs[0]


def test_exclude_self_on_update():
    peers = [_Peer(9, "self", "1.1.1.1", 57051, ["2082=127.0.0.1:2082"])]
    assert (
        find_iran_port_conflicts(
            iran_ip="1.1.1.1",
            control_port=57051,
            port_forwards=["2082=127.0.0.1:2082"],
            peers=peers,
            exclude_pulse_id=9,
        )
        == []
    )


def test_merge_peer_forward_ports_does_not_overwrite():
    peers = [
        _Peer(1, "a", "10.0.0.1", 1, ["2082=127.0.0.1:2082"]),
        _Peer(2, "b", "10.0.0.1", 2, ["443=127.0.0.1:443"]),
        _Peer(3, "c", "10.0.0.2", 3, ["8443=127.0.0.1:8443"]),
    ]
    ips, ports = merge_peer_forward_ports(peers, exclude_pulse_id=99)
    assert ips == {"10.0.0.1", "10.0.0.2"}
    assert ports["10.0.0.1"] == {2082, 443}
    assert ports["10.0.0.2"] == {8443}


def test_shared_iran_two_open_ports_allows_distinct_third_port():
    peers = [
        _Peer(1, "eu1-a", "1.1.1.1", 50001, ["8443"]),
        _Peer(2, "eu1-b", "1.1.1.1", 50002, ["2053"]),
    ]
    assert (
        find_iran_port_conflicts(
            iran_ip="1.1.1.1",
            control_port=50003,
            port_forwards=["2087"],
            peers=peers,
        )
        == []
    )


def test_cross_conflict_control_and_forward_ports():
    peers = [_Peer(1, "eu1", "1.1.1.1", 50001, ["8443", "2053"])]
    msgs_ctl = find_iran_port_conflicts(
        iran_ip="1.1.1.1",
        control_port=8443,
        port_forwards=["2087"],
        peers=peers,
    )
    assert msgs_ctl and "8443" in msgs_ctl[0]

    msgs_fwd = find_iran_port_conflicts(
        iran_ip="1.1.1.1",
        control_port=50002,
        port_forwards=["50001"],
        peers=peers,
    )
    assert msgs_fwd and "50001" in msgs_fwd[0]


def test_self_conflict_control_equals_forward_and_duplicate_forwards():
    msgs_self = find_iran_port_conflicts(
        iran_ip="1.1.1.1",
        control_port=2087,
        port_forwards=["2087"],
        peers=[],
    )
    assert msgs_self and "2087" in msgs_self[0]

    msgs_dup = find_iran_port_conflicts(
        iran_ip="1.1.1.1",
        control_port=50003,
        port_forwards=["2087", "2087=443"],
        peers=[],
    )
    assert msgs_dup and "2087" in msgs_dup[0]


def test_agent_script_isolates_sibling_env_during_join():
    """Regression: sibling .env sourcing during join overwrote PORT_FORWARDS (e.g. 2087 -> 8443/2053)."""
    import re
    from pathlib import Path

    script = Path("scripts/hpx-pulse-agent.sh").read_text(encoding="utf-8")

    # load_env_file must clear prior pulse vars before sourcing.
    load_block = re.search(r"load_env_file\(\)\s*\{.*?\n\}", script, re.DOTALL)
    assert load_block and "reset_pulse_env" in load_block.group(0)

    # cmd_join must not write .env before conflict checks.
    assert 'apply_panel_urls_from_json "$claim" 0' in script

    # verify_registrations_with_panel must run sibling load_env_file inside a subshell and skip current join ID.
    verify_block = re.search(r"verify_registrations_with_panel\(\)\s*\{.*?\n\}", script, re.DOTALL)
    assert verify_block
    vb = verify_block.group(0)
    assert 'if [ -n "$skip_revoke" ] && [ "$pid" = "$skip_revoke" ]; then' in vb
    assert "(\n      load_env_file" in vb

    # free_orphan_listen_port must never source peer .env into parent shell.
    free_block = re.search(r"free_orphan_listen_port\(\)\s*\{.*?\n\}", script, re.DOTALL)
    assert free_block and "load_env_file" not in free_block.group(0)

    # remove_pulse_local_state must isolate load_env_file in a subshell and target hpx-pulse-tunnel-${pid} directly.
    rm_block = re.search(r"remove_pulse_local_state\(\)\s*\{.*?\n\}", script, re.DOTALL)
    assert rm_block
    rb = rm_block.group(0)
    assert 'svc="hpx-pulse-tunnel-${pid}"' in rb
    assert "(\n      load_env_file" in rb

    # migrate_legacy_agent_registration must never resurrect deleted pulses once AGENTS_DIR is populated.
    mig_block = re.search(r"migrate_legacy_agent_registration\(\)\s*\{.*?\n\}", script, re.DOTALL)
    assert mig_block and 'compgen -G "$AGENTS_DIR/*.env"' in mig_block.group(0)


@pytest.mark.asyncio
async def test_shared_iran_third_pulse_token_claims_exact_port_2087(monkeypatch):
    """1 Iran + 2 Europe: existing 8443/2053 pulses must never bleed into new 2087 pulse claim."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from app.db.models import HpxPulseStatus
    from app.models.hpx_pulse import HpxPulseAgentClaimRequest, HpxPulseCreate
    from app.operation import hpx_pulse as pulse_op
    from app.operation.hpx_pulse import HpxPulseOperation
    from app.utils.crypto import hash_api_key

    store: list[SimpleNamespace] = []

    def _make_row(pid: int, name: str, abroad_ip: str, control_port: int, port_forwards: list[str]):
        return SimpleNamespace(
            id=pid,
            name=name,
            status=HpxPulseStatus.running,
            enabled=True,
            engine="hpx",
            profile_id="pulse-reverse-tcp-stealth",
            goal="mobile",
            tunnel_mode="reverse_stealth",
            carrier="stealth",
            preset="balance",
            token_encrypted=f"enc::tok-{pid}",
            iran_public_ip="185.10.10.10",
            abroad_public_ip=abroad_ip,
            control_port=control_port,
            local_ip_iran="10.10.0.1/30",
            local_ip_abroad="10.10.0.2/30",
            port_forwards=list(port_forwards),
            domain=None,
            sni_hint=None,
            advice_json=None,
            note=None,
            spoof_config=None,
            iran_join_token_hash=None,
            iran_join_token_expires_at=None,
            abroad_join_token_hash=None,
            abroad_join_token_expires_at=None,
            iran_agent_key_hash=hash_api_key(f"iran-key-{pid}"),
            abroad_agent_key_hash=hash_api_key(f"abroad-key-{pid}"),
            iran_agent_claimed_at=datetime.now(UTC),
            abroad_agent_claimed_at=datetime.now(UTC),
            iran_agent_last_seen=datetime.now(UTC),
            abroad_agent_last_seen=datetime.now(UTC),
            iran_agent_host="iran-1",
            abroad_agent_host=f"eu-{pid}",
            iran_agent_command=None,
            abroad_agent_command=None,
            latency_ms=None,
            packet_loss_pct=None,
            message="HPX tunnel active",
            last_status_change=datetime.now(UTC),
            auto_restart_interval_minutes=None,
            last_auto_restart_at=None,
            auto_heal_enabled=True,
            last_heal_at=None,
            last_heal_action=None,
            last_health_check=None,
            backup_pulse_id=None,
            auto_failover=False,
            auto_failback=True,
            failover_active=False,
            priority=0,
            last_failover_at=None,
            diag_report=None,
            bytes_up=0,
            bytes_down=0,
            created_at=datetime.now(UTC),
        )

    store.append(_make_row(1, "eu1_8443", "45.1.1.1", 50001, ["8443"]))
    store.append(_make_row(2, "eu1_2053", "45.1.1.1", 50002, ["2053"]))

    class _FakeDb:
        async def flush(self):
            return None

        async def commit(self):
            return None

        async def rollback(self):
            return None

    async def fake_get_pulses(_db, offset=0, limit=50, name=None, **_kwargs):
        rows = [r for r in store if not name or name.lower() in r.name.lower()]
        return rows[offset : offset + limit], len(rows)

    async def fake_create(_db, *, model, token_encrypted, profile_id, tunnel_mode, carrier, preset, advice_json, spoof_config=None):
        row = _make_row(3, model.name, model.abroad_public_ip, model.control_port, list(model.port_forwards))
        row.iran_public_ip = model.iran_public_ip
        row.token_encrypted = token_encrypted
        row.profile_id = profile_id
        row.tunnel_mode = tunnel_mode
        row.carrier = carrier
        row.preset = preset
        row.advice_json = advice_json
        row.spoof_config = spoof_config
        row.iran_agent_key_hash = None
        row.abroad_agent_key_hash = None
        store.append(row)
        return row

    async def fake_by_join_hash(_db, token_hash, side):
        col = "iran_join_token_hash" if side == "iran" else "abroad_join_token_hash"
        return next((r for r in store if getattr(r, col) == token_hash), None)

    async def fake_update(_db, db_pulse, data):
        for k, v in data.items():
            setattr(db_pulse, k, v)
        return db_pulse

    async def fake_panel_url(_self, request_base=None):
        return "https://panel.example.test"

    async def fake_encrypt(_self, _db, token):
        return f"enc::{token}"

    async def fake_decrypt(_self, _db, db_pulse):
        return db_pulse.token_encrypted.removeprefix("enc::")

    async def fake_iran_cmds(_self, panel_url, token):
        return f"curl iran {token}", f"curl iran-alt {token}"

    async def fake_panel_urls(panel_url):
        return panel_url, "https://9.9.9.9"

    monkeypatch.setattr(pulse_op, "get_hpx_pulses", fake_get_pulses)
    monkeypatch.setattr(pulse_op, "create_hpx_pulse", fake_create)
    monkeypatch.setattr(pulse_op, "get_hpx_pulse_by_join_token_hash", fake_by_join_hash)
    monkeypatch.setattr(pulse_op, "update_hpx_pulse", fake_update)
    monkeypatch.setattr(pulse_op, "_panel_urls_for_agents", fake_panel_urls)
    monkeypatch.setattr(HpxPulseOperation, "_panel_url", fake_panel_url)
    monkeypatch.setattr(HpxPulseOperation, "_encrypt_token", fake_encrypt)
    monkeypatch.setattr(HpxPulseOperation, "_decrypt_token", fake_decrypt)
    monkeypatch.setattr(HpxPulseOperation, "_iran_join_commands", fake_iran_cmds)

    op = HpxPulseOperation.__new__(HpxPulseOperation)
    db = _FakeDb()

    created = await op.create_pulse(
        db,
        admin=SimpleNamespace(),
        model=HpxPulseCreate(
            name="eu2_2087",
            iran_public_ip=" 185.10.10.10 ",
            abroad_public_ip=" 45.2.2.2 ",
            goal="mobile",
            control_port=50003,
            port_forwards=[" 2087 "],
        ),
        panel_url="https://panel.example.test",
    )
    assert created.pulse.iran_public_ip == "185.10.10.10"
    assert created.pulse.port_forwards == ["2087"]
    assert created.iran_join_token

    boot = await op.claim_agent(
        db,
        model=HpxPulseAgentClaimRequest(join_token=created.iran_join_token, host="iran-1", side="iran"),
        panel_url="https://panel.example.test",
    )
    assert boot.pulse_id == 3
    assert boot.control_port == 50003
    assert boot.port_forwards == ["2087"]
    assert '"2087=127.0.0.1:2087"' in boot.tunnel_toml
    assert "8443" not in boot.tunnel_toml
    assert "2053" not in boot.tunnel_toml
