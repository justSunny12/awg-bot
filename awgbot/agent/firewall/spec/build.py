"""build.py — спецификация таблицы файервола хоста: из фактов порта `Sources`
сразу в договор службы хоста (`HostSpec`).

Таблица собирается всегда, в одной из двух форм: с фильтром и без него (только
NAT пользователей и то, что закрыто и без фильтра: карантин, пара, ответчик
кворума, частные адреса в WAN, зона резерва). Какая — решает `filter`; список
входа можно подставить вместо настроек: так собирается таблица пробы, которую
ещё не записали.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, replace
from typing import Final, Sequence, cast

from awgbot.agent.firewall.spec import resolve as _resolve
from awgbot.agent.firewall.spec.allow import Resolve, allowed
from awgbot.agent.firewall.spec.sources import Facts, Sources, Zone
from awgbot.common.nets import is_ipv4
from awgbot.core.fw.model import HostNote, HostSpec, Phase, Quarantine
from awgbot.proto.types import Addr4, IfName, Port

_PHASES: Final = ("", "idle", "taking", "serving", "relay")


class SpecError(ValueError):
    """Факт не по форме, и таблица по нему не собирается: `field` — какой, `value` — что пришло."""

    def __init__(self, field: str, value: str) -> None:
        super().__init__(f"{field}: {value!r}")
        self.field = field
        self.value = value


@dataclass(frozen=True)
class Spec:
    """Собранная таблица и то, что о списке входа нужно экрану: имена, что не
    разрешились, и те из них, что стоят прежними адресами."""
    host: HostSpec
    unresolved: tuple[str, ...]
    held: tuple[str, ...]


def build(src: Sources, allow: Sequence[str] | None = None, filter: bool | None = None,
          resolve: Resolve = _resolve.resolve) -> Spec:
    """Таблица по фактам `src`. `allow` — список входа вместо настроек, `filter` —
    форма вместо настроек (`None` — как в настройках); `resolve` — чем разрешать
    имена списка. Отказ источника — его исключение; факт не по форме — `SpecError`."""
    f = src.facts()
    links = list(f.link_ifs)
    entries = list(allow) if allow is not None else list(f.allow)
    a = allowed(entries, resolve, src.held_hosts)
    admin = admin4(src.admin_addrs())
    extra = [int(p) for p in src.channel_extra() if int(p) and int(p) != f.channel_port]
    pair, probe, ztg = f.pair, f.probe, f.zone_tg
    host = HostSpec(
        ssh_port=Port(int(f.ssh_port)),
        ssh_allow4=tuple(a.v4),
        ssh_allow6=tuple(a.v6),
        ssh_open=not a.v4 and not a.v6,
        ssh_notes=tuple(HostNote(name, tuple(nets)) for name, nets in sorted(a.hosts.items())),
        tunnel_nets4=tuple(f.tunnel_nets4),
        tunnel_admin4=tuple(Addr4(x) for x in admin),
        tunnel_ifs=_ifs(f.tunnel_ifs),
        udp_ports=_ports((*f.awg_ports, *f.zone_link_ports)),
        open_tcp=_ports(f.open_tcp),
        open_udp=_ports(f.open_udp),
        nat_exclude_ifs=_ifs(_nat_exclude(f)),
        filter=f.enabled if filter is None else bool(filter),
        peer_link_ifs=_ifs(_transit(links, src.transit_links())),
        peer_link_block=_ifs(links if len(links) >= 2 else ()),
        link_peers4=tuple(Addr4(x) for x in f.link_peers4),
        link_ifs=_ifs(links),
        link_channel_port=int(f.channel_port or 0),
        # прежние порты канала после смены — открыты тоже (сколько держать, решает источник)
        link_channel_extra=_ports(extra),
        admin_dns4=_addr(f.admin_dns4),
        lan_space4=f.lan_space4 or None,
        wan_ifs=_ifs(f.wan_ifs),
        quarantine_ifs=_ifs(f.quarantine_ifs),
        quarantine_pairs=tuple(Quarantine(IfName(q.link), Addr4(q.vps4), Addr4(q.gw4)) for q in f.quarantine),
        pair_if=_if(pair.link) if pair else None,
        pair_peer4=_addr(pair.peer4) if pair else None,
        pair_port=int(pair.port or 0) if pair else 0,
        probe_if=_if(probe.link) if probe else None,
        probe_net4=(probe.net4 or None) if probe else None,
        probe_resp4=_addr(probe.resp4) if probe else None,
        probe_port=int(probe.port or 0) if probe else 0,
        zone_tg_if=_if(ztg.link) if ztg else None,
        zone_tg_net4=(ztg.net4 or None) if ztg else None,
        tg_out4=tuple(ztg.out4) if ztg else (),
        rfp_offer4=_addr(f.rfp_offer4),
        rfp_self4=_addr(f.rfp_self4),
    )
    return Spec(host=_with_zone(host, f.zone), unresolved=tuple(a.bad), held=tuple(a.held))


def admin4(addrs: Sequence[str]) -> list[str]:
    """Адреса устройств администратора так, как их берёт таблица: только IPv4, без
    повторов, по порядку адресов."""
    return sorted({str(ipaddress.ip_address(x)) for x in addrs if is_ipv4(x)}, key=ipaddress.ip_address)


def _with_zone(host: HostSpec, z: Zone | None) -> HostSpec:
    """Таблица с полями гостевой зоны. Пересылка хвоста записана в состоянии строкой
    «адрес:порт» — здесь она разбирается на адрес и порт. Фаза не из перечня —
    как без зоны (прочие поля — как пришли)."""
    if z is None:
        return host
    relay_host, relay_port = None, 0
    if z.relay_to:
        to, _, port = z.relay_to.rpartition(":")
        if not to or not port.isdigit():
            raise SpecError("relay_to", z.relay_to)
        relay_host, relay_port = Addr4(to), int(port)
    return replace(
        host,
        guest_phase=cast(Phase, z.phase if z.phase in _PHASES else ""),
        guest_udp_port=int(z.udp_port or 0),
        guest_udp_ports=_ports(z.udp_ports),
        guest_veth_if=_if(z.veth_if),
        guest_zone4=_addr(z.zone4),
        guest_zone_net4=z.zone_net4 or None,
        guest_pool4=tuple(z.pool4),
        guest_webhook_port=int(z.webhook_port or 0),
        tg_pool4=tuple(z.tg_pool4),
        guest_rf_if=_if(z.rf_if),
        guest_rf_zone4=_addr(z.rf_zone4),
        relay_host4=relay_host,
        relay_port=relay_port,
        relay_udp_port=int(z.relay_udp_port or 0),
        relay_udp_ports=_ports(z.relay_udp_ports),
    )


def _nat_exclude(f: Facts) -> list[str]:
    """Куда трафик пользователей уходит без маскарада: интерфейсы AWG сервера
    (пир → пир) и линки шлюзов (шлюз маскарадит сам и должен видеть настоящий
    адрес пользователя для исключений). Наружу — всё остальное."""
    out = list(f.tunnel_ifs)
    for name in f.link_ifs:
        if name not in out:
            out.append(name)
    return out


def _transit(links: Sequence[str], transit: Sequence[str]) -> list[str]:
    """Линки, между которыми открыт транзит линк ↔ линк: линки слотов с
    VPN-транзитом (связь подсетей — его часть), которые есть на хосте, — только
    при двух и больше. Без наборов подсетей: что едет, ограничивает AllowedIPs
    на стороне шлюза."""
    want = [str(t) for t in transit if str(t) in links]
    out = list(dict.fromkeys(want))
    return out if len(out) >= 2 else []


def _ifs(names: Sequence[str]) -> tuple[IfName, ...]:
    return tuple(IfName(str(n)) for n in names)


def _ports(ps: Sequence[int]) -> tuple[Port, ...]:
    return tuple(Port(int(p)) for p in ps)


def _if(value: str) -> IfName | None:
    return IfName(value) if value else None


def _addr(value: str) -> Addr4 | None:
    return Addr4(value) if value else None
