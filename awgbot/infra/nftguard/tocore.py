"""tocore.py — часть пакета nftguard (см. __init__): спецификация таблицы в виде
договора core.

Сборщик (`collect.build_spec`) складывает `GuardSpec` — с пустыми строками на
месте «нет» и со сведениями для экрана (`unresolved`, `ssh_held`), которые
таблице не нужны. Core принимает `HostSpec`: только то, что идёт в текст, и
`None` на месте «нет». Значение не по форме — `GuardError` здесь, до core.
"""
from __future__ import annotations

from awgbot.core.fw.model import HostNote, HostSpec, Quarantine
from awgbot.infra import nftguard as pkg       # имена пакета — через него: их подменяют тесты
from awgbot.proto.types import Addr4, IfName, Port

_PHASES = ("", "idle", "taking", "serving", "relay")


def _addr(value: object) -> Addr4 | None:
    return Addr4(str(value)) if value else None


def _if(value: object) -> IfName | None:
    return IfName(str(value)) if value else None


def _net(value: object) -> str | None:
    return str(value) if value else None


def to_host(spec: pkg.GuardSpec) -> HostSpec:
    """`GuardSpec` → `HostSpec`. Пересылка хвоста записана у сборщика строкой
    «адрес:порт» — здесь она разбирается на адрес и порт."""
    relay_host, relay_port = None, 0
    if spec.relay_to:
        host, _, port = str(spec.relay_to).rpartition(":")
        if not host or not port.isdigit():
            raise pkg.GuardError(f"пересылка хвоста: «{spec.relay_to}» не «адрес:порт»")
        relay_host, relay_port = Addr4(host), int(port)
    phase = spec.guest_phase if spec.guest_phase in _PHASES else ""
    try:
        return HostSpec(
            ssh_port=Port(int(spec.ssh_port)),
            ssh_allow4=tuple(str(n) for n in spec.ssh_allow4),
            ssh_allow6=tuple(str(n) for n in spec.ssh_allow6),
            ssh_open=bool(spec.ssh_open),
            ssh_notes=tuple(HostNote(str(name), tuple(str(n) for n in nets))
                            for name, nets in sorted((spec.ssh_hosts or {}).items())),
            tunnel_nets4=tuple(str(n) for n in spec.tunnel_nets4),
            tunnel_admin4=tuple(Addr4(str(a)) for a in spec.tunnel_admin4),
            tunnel_ifs=tuple(IfName(str(i)) for i in spec.tunnel_ifs),
            udp_ports=tuple(Port(int(p)) for p in spec.udp_ports),
            open_tcp=tuple(Port(int(p)) for p in spec.open_tcp),
            open_udp=tuple(Port(int(p)) for p in spec.open_udp),
            own_forward=bool(spec.own_forward),
            nat=bool(spec.nat),
            nat_exclude_ifs=tuple(IfName(str(i)) for i in spec.nat_exclude_ifs),
            filter=bool(spec.filter),
            peer_link_ifs=tuple(IfName(str(i)) for i in spec.peer_link_ifs),
            peer_link_block=tuple(IfName(str(i)) for i in spec.peer_link_block),
            link_peers4=tuple(Addr4(str(a)) for a in spec.link_peers4),
            link_ifs=tuple(IfName(str(i)) for i in spec.link_ifs),
            link_channel_port=int(spec.link_channel_port or 0),
            link_channel_extra=tuple(Port(int(p)) for p in spec.link_channel_extra),
            admin_dns4=_addr(spec.admin_dns4),
            lan_space4=_net(spec.lan_space4),
            wan_ifs=tuple(IfName(str(i)) for i in spec.wan_ifs),
            quarantine_ifs=tuple(IfName(str(i)) for i in spec.quarantine_ifs),
            quarantine_pairs=tuple(Quarantine(IfName(str(link)), Addr4(str(vps)), Addr4(str(gw)))
                                   for link, vps, gw in spec.quarantine_pairs),
            pair_if=_if(spec.pair_if),
            pair_peer4=_addr(spec.pair_peer4),
            pair_port=int(spec.pair_port or 0),
            guest_phase=phase,                                   # type: ignore[arg-type]
            guest_udp_port=int(spec.guest_udp_port or 0),
            guest_udp_ports=tuple(Port(int(p)) for p in spec.guest_udp_ports),
            guest_veth_if=_if(spec.guest_veth_if),
            guest_zone4=_addr(spec.guest_zone4),
            guest_zone_net4=_net(spec.guest_zone_net4),
            guest_pool4=tuple(str(n) for n in spec.guest_pool4),
            guest_webhook_port=int(spec.guest_webhook_port or 0),
            tg_pool4=tuple(str(n) for n in spec.tg_pool4),
            guest_rf_if=_if(spec.guest_rf_if),
            guest_rf_zone4=_addr(spec.guest_rf_zone4),
            relay_host4=relay_host,
            relay_port=relay_port,
            relay_udp_port=int(spec.relay_udp_port or 0),
            relay_udp_ports=tuple(Port(int(p)) for p in spec.relay_udp_ports),
            probe_if=_if(spec.probe_if),
            probe_net4=_net(spec.probe_net4),
            probe_resp4=_addr(spec.probe_resp4),
            probe_port=int(spec.probe_port or 0),
            probe_block4=str(spec.probe_block4),
            zone_tg_if=_if(spec.zone_tg_if),
            zone_tg_net4=_net(spec.zone_tg_net4),
            tg_out4=tuple(str(n) for n in spec.tg_out4),
            rfp_offer4=_addr(spec.rfp_offer4),
            rfp_self4=_addr(spec.rfp_self4),
        )
    except (TypeError, ValueError) as e:
        raise pkg.GuardError(f"спецификация файервола не собрана: {e}") from None
