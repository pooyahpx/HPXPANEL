"""Pulse on tunnel engine v2: removed carriers, mux windows, agent upgrades."""

import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.models.hpx_pulse import PulseAdviseRequest
from app.services.hpx_pulse import engine_mirror
from app.services.hpx_pulse.advisor import _PROFILES, advise
from app.services.hpx_pulse.tunnel_render import effective_carrier, render_for_side

AGENT = Path(__file__).resolve().parents[1] / "scripts" / "hpx-pulse-agent.sh"


def _pulse(**kw):
    base = {
        "tunnel_mode": "direct_l3",
        "carrier": "pck",
        "preset": "balance",
        "port_forwards": ["443"],
        "profile_id": "",
        "domain": None,
        "spoof_config": None,
        "iran_public_ip": "203.0.113.1",
        "abroad_public_ip": "203.0.113.2",
        "control_port": 9067,
    }
    return SimpleNamespace(**(base | kw))


@pytest.mark.parametrize("carrier", ["udp", "quic", "", None, "UDP"])
def test_removed_direct_carriers_run_on_pck(carrier):
    for side in ("iran", "abroad"):
        cfg = tomllib.loads(render_for_side(side, _pulse(carrier=carrier), "t"))
        assert cfg["l3"]["carrier"] == "pck"


def test_reverse_udp_and_quic_are_untouched():
    assert effective_carrier("reverse_quic", "quic") == "quic"
    cfg = tomllib.loads(render_for_side("iran", _pulse(tunnel_mode="reverse_udp", carrier="udp"), "t"))
    assert cfg["server"]["transport"] == "udp"


def test_no_profile_uses_a_removed_carrier():
    for pid, meta in _PROFILES.items():
        assert effective_carrier(meta["tunnel_mode"], meta["carrier"]) == meta["carrier"], pid


@pytest.mark.parametrize("mode", ["reverse_tcpmux", "reverse_wssmux", "reverse_kcp", "reverse_xdi"])
def test_mux_stream_window_is_not_a_speed_limit(mode):
    for side, table in (("iran", "server"), ("abroad", "client")):
        cfg = tomllib.loads(render_for_side(side, _pulse(tunnel_mode=mode), "t"))[table]
        assert cfg["mux_version"] == 2
        assert cfg["mux_streambuffer"] == 2 * 1024 * 1024
        assert cfg["mux_recievebuffer"] == 16 * 1024 * 1024


@pytest.mark.parametrize(
    ("forwards", "remote"),
    [(["443"], False), (["443=127.0.0.1:8443"], False), (["443=8443"], False), (["443=10.0.0.5:8443"], True)],
)
def test_pck_remote_targets_only_for_other_hosts(forwards, remote):
    abroad = tomllib.loads(render_for_side("abroad", _pulse(port_forwards=forwards), "t"))
    assert abroad["l3"].get("pck_remote_targets", False) is remote


def test_reverse_udp_is_never_offered_for_broken_tcp_paths():
    for goal in ("hard", "mobile", "stealth", "balanced", "fast"):
        res = advise(PulseAdviseRequest(goal=goal, cpu_cores=2, ram_mb=2048, udp_reachable=True))
        assert "pulse-reverse-udp" not in {p.profile_id for p in res.profiles[:5]}
        udp = next(p for p in res.profiles if p.profile_id == "pulse-reverse-udp")
        assert any("UDP only" in w for w in udp.warnings)


def test_engine_pin_fallbacks_agree():
    pin = engine_mirror.engine_version()
    assert f'pinned_ver="{pin}"' in AGENT.read_text(encoding="utf-8")
    assert f'engine_version="{pin}"' in engine_mirror.install_script_path().read_text(encoding="utf-8")


def test_agent_install_engine_keeps_the_force_flag():
    assert 'install-engine) cmd_install_engine "$@" ;;' in AGENT.read_text(encoding="utf-8")


@pytest.mark.parametrize("mode", ["reverse_kcp", "reverse_xdi"])
@pytest.mark.parametrize("preset", ["balance", "turbo", "aggressive"])
def test_kcp_tuning_is_written_and_equal_on_both_ends(mode, preset):
    pulse = _pulse(tunnel_mode=mode, preset=preset)
    iran = tomllib.loads(render_for_side("iran", pulse, "t"))["server"]
    abroad = tomllib.loads(render_for_side("abroad", pulse, "t"))["client"]
    keys = {k for k in iran if k.startswith("kcp_")}
    assert {"kcp_nodelay", "kcp_datashards", "kcp_parityshards"} <= keys
    assert all(iran[k] == abroad[k] for k in keys)


def test_tcp_transports_carry_no_kcp_keys():
    assert "kcp_" not in render_for_side("iran", _pulse(tunnel_mode="reverse_tcpmux"), "t")
