"""Prevent shared-Iran pulses from colliding on control / forward listen ports."""

from __future__ import annotations

from app.services.hpx_pulse.config_linker import forward_listen_ports


class IranPortConflictError(ValueError):
    """Raised when two pulses on the same Iran IP share control or forward ports."""


def _parsed_forward_ports(port_forwards: list[str] | None) -> list[int]:
    """External listen ports preserving duplicates for conflict detection."""
    out: list[int] = []
    for raw in port_forwards or []:
        left = str(raw).split("=", 1)[0].strip()
        left = left.split(":", 1)[0].strip()
        if left.isdigit():
            port = int(left)
            if 1 <= port <= 65535:
                out.append(port)
    return out


def find_iran_port_conflicts(
    *,
    iran_ip: str | None,
    control_port: int | None,
    port_forwards: list[str] | None,
    peers: list,
    exclude_pulse_id: int | None = None,
) -> list[str]:
    """Return human-readable conflict messages (empty = OK)."""
    iran = (iran_ip or "").strip()
    if not iran:
        return []
    parsed_forwards = _parsed_forward_ports(port_forwards)
    my_forwards = set(parsed_forwards)
    my_control = int(control_port) if control_port else None
    conflicts: list[str] = []

    seen: set[int] = set()
    dups = sorted({p for p in parsed_forwards if p in seen or seen.add(p)})
    if dups:
        conflicts.append(f"Duplicate forward listen port(s) {dups} on Iran {iran}")
    if my_control and my_control in my_forwards:
        conflicts.append(
            f"Control port {my_control} cannot also be used as a forward listen port on Iran {iran}"
        )

    for peer in peers:
        if exclude_pulse_id is not None and getattr(peer, "id", None) == exclude_pulse_id:
            continue
        peer_iran = (getattr(peer, "iran_public_ip", None) or "").strip()
        if peer_iran != iran:
            continue
        peer_name = getattr(peer, "name", None) or f"#{getattr(peer, 'id', '?')}"
        peer_control_raw = getattr(peer, "control_port", None)
        peer_control = int(peer_control_raw) if peer_control_raw else None
        peer_forwards = forward_listen_ports(getattr(peer, "port_forwards", None))

        if my_control and peer_control and my_control == peer_control:
            conflicts.append(
                f"Control port {my_control} already used by Pulse «{peer_name}» on Iran {iran}"
            )
        if my_control and my_control in peer_forwards:
            conflicts.append(
                f"Control port {my_control} collides with forward port of Pulse «{peer_name}» on Iran {iran}"
            )
        if peer_control and peer_control in my_forwards:
            conflicts.append(
                f"Forward listen port {peer_control} collides with control port of Pulse «{peer_name}» on Iran {iran}"
            )
        overlap = sorted(my_forwards & peer_forwards)
        if overlap:
            conflicts.append(
                f"Forward listen port(s) {overlap} already used by Pulse «{peer_name}» on Iran {iran}"
            )
    return conflicts


def merge_peer_forward_ports(peers: list, *, exclude_pulse_id: int | None = None) -> tuple[set[str], dict[str, set[int]]]:
    """Build peer Iran IP set and merged forward-port map (never overwrite same IP)."""
    peer_iran_ips: set[str] = set()
    peer_forward_ports: dict[str, set[int]] = {}
    for peer in peers:
        if exclude_pulse_id is not None and getattr(peer, "id", None) == exclude_pulse_id:
            continue
        pip = (getattr(peer, "iran_public_ip", None) or "").strip()
        if not pip:
            continue
        peer_iran_ips.add(pip)
        peer_forward_ports.setdefault(pip, set()).update(forward_listen_ports(getattr(peer, "port_forwards", None)))
    return peer_iran_ips, peer_forward_ports
