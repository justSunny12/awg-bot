"""allow.py — список входа снаружи в наборы таблицы: адреса, сети и имена;
адреса имён с удержанием прежних; наборы без пересечений."""
from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Sequence

from awgbot.common.nets import classify, noverlap

# строки журнала — те же и под тем же именем, что у прежнего сборщика таблицы
log = logging.getLogger("awgbot.nftguard")

Resolve = Callable[[str], Sequence[str]]               # имя → его адреса; пусто — не разрешилось
Held = Callable[[], Mapping[str, Sequence[str]]]       # имя → адреса, с которыми оно стоит в таблице сейчас


@dataclass(frozen=True)
class Split:
    """Список по родам: адреса и сети обоих семейств (с повторами, в порядке
    списка), имена, что не разрешились, и адреса каждого разрешившегося имени."""
    v4: list[str]
    v6: list[str]
    bad: list[str]
    hosts: dict[str, list[str]]


@dataclass(frozen=True)
class Allowed:
    """Наборы для таблицы. `hosts` — имя → его адреса (строки-пометки в файле
    таблицы); `held` — имена, что не разрешились, но стоят прежними адресами."""
    v4: list[str]
    v6: list[str]
    bad: list[str]
    hosts: dict[str, list[str]]
    held: list[str]


def _order(net: str) -> tuple[int, int, int]:
    """Порядок сетей имени в пометке: IPv4 раньше IPv6, внутри семейства — по адресу и длине."""
    n = ipaddress.ip_network(net)
    return n.version, int(n.network_address), n.prefixlen


def split(entries: Iterable[object], resolve: Resolve) -> Split:
    """Записи списка по родам; запись не по форме — мимо, строкой в журнал."""
    v4: list[str] = []
    v6: list[str] = []
    bad: list[str] = []
    hosts: dict[str, list[str]] = {}
    for raw in entries:
        try:
            kind, val = classify(raw)
        except ValueError as e:
            log.warning("firewall.ssh_allow: %s — пропущено", e)
            continue
        if kind == "4":
            v4.append(val)
        elif kind == "6":
            v6.append(val)
        else:
            ips = resolve(val)
            if not ips:
                bad.append(val)
            nets = []
            for ip in ips:
                try:
                    nets.append(str(ipaddress.ip_network(ip)))     # 203.0.113.9 → …/32, как CIDR
                except ValueError:
                    continue
            if nets:
                # имя с адресами обоих семейств (A и AAAA): сети разных семейств между собой не сравниваются
                hosts[val] = sorted(set(nets), key=_order)
            for net in nets:
                (v4 if ":" not in net else v6).append(net)
    return Split(v4, v6, bad, hosts)


def allowed(entries: Iterable[object], resolve: Resolve, held_hosts: Held) -> Allowed:
    """Наборы списка входа.

    Имя не разрешается (DNS молчит, а кэша нет — после рестарта) — держим
    адреса, с которыми оно стоит в таблице (`held_hosts`): иначе список из
    одних имён давал пустые наборы, и фильтр открывал SSH всем. Удержанные
    адреса спрашиваются, только если неразрешившиеся имена есть. Наборы — без
    пересечений."""
    s = split(entries, resolve)
    v4, v6, hosts = list(s.v4), list(s.v6), dict(s.hosts)
    held: list[str] = []
    if s.bad:
        prev = held_hosts()
        for name in s.bad:
            nets = list(prev.get(name) or ())
            if not nets:
                continue
            held.append(name)
            hosts[name] = nets
            for net in nets:
                (v4 if ":" not in net else v6).append(net)
    if held:
        log.warning("firewall.ssh_allow: не резолвятся %s — держу прежние адреса из таблицы", ", ".join(held))
    return Allowed(v4=noverlap(sorted(set(v4), key=ipaddress.ip_network)),
                   v6=noverlap(sorted(set(v6), key=ipaddress.ip_network)),
                   bad=s.bad, hosts=hosts, held=held)
