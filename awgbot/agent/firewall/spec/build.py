"""build.py — спецификация таблицы из фактов, настроек и списка входа сразу в договор службы хоста.

Таблица собирается всегда, в одной из двух форм: с фильтром и «только NAT» (NAT пользователей и то,
что закрыто и без фильтра: карантин, пара, ответчик кворума, частные адреса в WAN, зона резерва).
Постоянное правило входа по SSH из туннеля — в обеих формах: устройства администратора
(`tunnel_admin4`) и туннельные записи списка (`tunnel_ssh4`) на портах правила — порт таблицы и порты,
которые слушает sshd; sshd не узнать — порт таблицы и порты правила принятой таблицы (по незнанию правило
не сужается и не переставляется на догадку). Список входа и форму можно подставить вместо настроек: так
собирается таблица пробы, которую ещё не записали.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, replace
from typing import Final, Sequence

from awgbot.agent.firewall.model import Zone
from awgbot.agent.firewall.spec.allow import Allowed
from awgbot.agent.firewall.spec.facts import Facts
from awgbot.common.nets import is_ipv4
from awgbot.core.fw.model import HostNote, HostSpec, Quarantine
from awgbot.proto.types import Addr4, IfName, Port

_PORT_MAX: Final = 65535


@dataclass(frozen=True)
class Spec:
    """Собранная таблица и то, что о списке входа нужно экранам."""
    host: HostSpec
    allowed: Allowed


def admin4(addrs: Sequence[str]) -> tuple[Addr4, ...]:
    """Адреса устройств администратора так, как их берёт таблица: только IPv4, без повторов, по порядку
    адресов."""
    got = sorted({str(ipaddress.ip_address(x)) for x in addrs if is_ipv4(x)}, key=ipaddress.ip_address)
    return tuple(Addr4(a) for a in got)


def ports(raw: Sequence[object]) -> tuple[Port, ...]:
    """Порты из настройки как записаны: числа вне портов и повторы — мимо, порядок записи."""
    out: list[int] = []
    for p in raw:
        try:
            n = int(str(p))
        except ValueError:
            continue
        if 1 <= n <= _PORT_MAX and n not in out:
            out.append(n)
    return tuple(Port(n) for n in out)


def rule_ports(ssh_port: int, sshd: Sequence[int] | None, accepted: HostSpec | None) -> tuple[Port, ...]:
    """Порты постоянного правила: порт таблицы и порты sshd; sshd не узнать — порт таблицы и порты правила
    принятой таблицы; её нет — порт таблицы."""
    got = {int(ssh_port)}
    if sshd is not None:
        got |= {int(p) for p in sshd}
    elif accepted is not None:
        got |= {int(p) for p in accepted.tunnel_ssh_ports}
    return tuple(Port(p) for p in sorted(got))


def _ifs(names: Sequence[str]) -> tuple[IfName, ...]:
    return tuple(IfName(str(n)) for n in names)


def build(f: Facts, a: Allowed, *, filter: bool, ssh_port: int, open_tcp: Sequence[object],
          open_udp: Sequence[object], sshd: Sequence[int] | None, accepted: HostSpec | None) -> Spec:
    links = list(f.link_ifs)
    transit = [t for t in f.transit_links if t in links]
    ex = f.extra
    pair, probe, ztg, rfp = ex.pair, ex.responder, ex.zone_tg, ex.rfpeer
    # трафик пользователей без маскарада — в интерфейсы AWG сервера (пир → пир) и линки шлюзов (шлюз
    # маскарадит сам и должен видеть настоящий адрес пользователя для исключений); наружу — всё прочее
    nat_exclude = list(dict.fromkeys([*f.tunnel_ifs, *links]))
    udp = list(f.awg_ports) + [int(p) for p in ex.zone_link_ports if int(p) not in f.awg_ports]
    host = HostSpec(
        ssh_port=Port(int(ssh_port)),
        ssh_allow4=tuple(a.v4),
        ssh_allow6=tuple(a.v6),
        ssh_open=not a.v4 and not a.v6,
        ssh_notes=tuple(HostNote(name, tuple(nets)) for name, nets in sorted(a.hosts.items())),
        tunnel_nets4=tuple(f.tunnel_nets4),
        tunnel_admin4=admin4(f.admin4),
        tunnel_ssh4=tuple(a.tunnel4),
        tunnel_ssh_ports=rule_ports(ssh_port, sshd, accepted),
        tunnel_ifs=_ifs(f.tunnel_ifs),
        udp_ports=tuple(Port(int(p)) for p in udp),
        open_tcp=ports(open_tcp),
        open_udp=ports(open_udp),
        nat_exclude_ifs=_ifs(nat_exclude),
        filter=bool(filter),
        # транзит линк ↔ линк — между линками с VPN-транзитом, только при двух и больше
        peer_link_ifs=_ifs(transit if len(transit) >= 2 else ()),
        peer_link_block=_ifs(links if len(links) >= 2 else ()),
        link_peers4=tuple(Addr4(x) for x in f.link_peers4),
        link_ifs=_ifs(links),
        link_channel_port=int(f.channel_port),
        link_channel_extra=tuple(Port(int(p)) for p in f.channel_extra),
        admin_dns4=None if f.admin_dns4 is None else Addr4(f.admin_dns4),
        lan_space4=f.lan_space4,
        wan_ifs=_ifs(f.wan_ifs),
        quarantine_ifs=_ifs(f.quarantine_ifs),
        quarantine_pairs=tuple(Quarantine(IfName(q.link), Addr4(q.vps4), Addr4(q.gw4)) for q in f.quarantine),
        pair_if=None if pair is None else pair.link,
        pair_peer4=None if pair is None else pair.peer4,
        pair_port=0 if pair is None else int(pair.port),
        probe_if=None if probe is None else probe.link,
        probe_net4=None if probe is None else str(probe.net4),
        probe_resp4=None if probe is None else probe.resp4,
        probe_port=0 if probe is None else int(probe.port),
        zone_tg_if=None if ztg is None else ztg.link,
        zone_tg_net4=None if ztg is None else str(ztg.net4),
        tg_out4=() if ztg is None else tuple(str(n) for n in ztg.out4),
        rfp_offer4=None if rfp is None else rfp.offer4,
        rfp_self4=None if rfp is None else rfp.self4,
    )
    return Spec(host=_with_zone(host, ex.zone), allowed=a)


def _with_zone(host: HostSpec, z: Zone | None) -> HostSpec:
    """Поля гостевой зоны резерва по её фазе: прочие поля фаза не несёт (пусты у порта)."""
    if z is None:
        return host
    first = int(z.udp_ports[0]) if z.udp_ports else 0
    serving = z.phase in ("taking", "serving")
    relay = z.phase == "relay" and z.relay_host4 is not None and bool(first)
    return replace(
        host,
        guest_phase=z.phase,
        guest_udp_port=first if serving else 0,
        guest_udp_ports=tuple(z.udp_ports) if serving else (),
        guest_veth_if=z.veth_if,
        guest_zone4=z.zone4,
        guest_zone_net4=None if z.zone_net4 is None else str(z.zone_net4),
        guest_pool4=tuple(str(n) for n in z.pool4),
        guest_webhook_port=int(z.webhook_port or 0),
        tg_pool4=tuple(str(n) for n in z.tg_pool4),
        guest_rf_if=z.rf_if,
        guest_rf_zone4=z.rf_zone4,
        relay_host4=z.relay_host4 if relay else None,
        relay_port=int(z.relay_port or 0) if relay else 0,
        relay_udp_port=first if relay else 0,
        relay_udp_ports=tuple(z.udp_ports) if relay else (),
    )


__all__ = ["Spec", "admin4", "build", "ports", "rule_ports"]
