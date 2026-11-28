"""build.py — спецификация таблицы из фактов, настроек и списка входа сразу в договор службы хоста.

Таблица собирается всегда, в одной из двух форм: с фильтром и «только NAT» (NAT пользователей и то,
что закрыто и без фильтра: карантин, частные адреса в WAN).
Постоянное правило входа по SSH из туннеля — в обеих формах: устройства администратора
(`tunnel_admin4`) и туннельные записи списка (`tunnel_ssh4`) на портах правила — порт таблицы и порты,
которые слушает sshd; sshd не узнать — порт таблицы и порты правила принятой таблицы (по незнанию правило
не сужается и не переставляется на догадку). Список входа и форму можно подставить вместо настроек: так
выключение фильтра ставит таблицу без него до записи настройки.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Final, Sequence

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
    # трафик пользователей без маскарада — в интерфейсы AWG сервера (пир → пир) и линки шлюзов (шлюз
    # маскарадит сам и должен видеть настоящий адрес пользователя для исключений); наружу — всё прочее
    nat_exclude = list(dict.fromkeys([*f.tunnel_ifs, *links]))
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
        udp_ports=tuple(Port(int(p)) for p in f.awg_ports),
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
    )
    return Spec(host=host, allowed=a)


__all__ = ["Spec", "admin4", "build", "ports", "rule_ports"]
