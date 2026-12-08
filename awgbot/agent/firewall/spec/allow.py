"""allow.py — список входа в наборы таблицы: адреса, сети и имена; адреса имён с удержанием прежних;
туннельные записи; наборы без пересечений.

Туннельная запись — адрес или сеть списка (в том числе адрес, в который разрешилось имя), лежащая
целиком внутри одной из подсетей пользователей: ей открыт вход из туннеля при любом положении фильтра.
Сеть, лишь содержащая подсеть пользователей (`0.0.0.0/0`, `10.0.0.0/8`), туннельной не считается —
иначе «открыть всем снаружи» тихо открыло бы и туннель. Туннельные записи считаются по списку до
схлопывания пересечений: адрес, названный человеком, не теряется оттого, что его покрыла внешняя сеть
того же списка. Схлопываются они в пределах своей подсети пользователей: общая сеть двух соседних
подсетей (окно переезда) легла бы за пределы каждой, а такую запись служба хоста отвергает вместе со всей
таблицей.

Имена спрашиваются разом, каждое в своём потоке: срок порта — на одно имя, и подряд N молчащих имён стоили
бы N сроков — чтение списка и такт сверки упирались бы в свой потолок уже на двух.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Sequence

from awgbot.agent.firewall.model import EntryShape
from awgbot.common.nets import classify, noverlap

log = logging.getLogger("awgbot.agent.firewall")

Resolve = Callable[[str], Sequence[str]]               # имя → его адреса; пусто — не разрешилось
Held = Callable[[], Mapping[str, Sequence[str]]]       # имя → адреса, с которыми оно стоит в принятой таблице

_WORKERS = 32                                          # потоков на разрешение имён одного списка


def shape(entry: object) -> EntryShape | None:
    """Чем запись не адрес, не сеть и не имя; `None` — запись по форме."""
    try:
        classify(entry)
        return None
    except ValueError:
        pass
    e = str(entry).strip()
    if not e:
        return "empty"
    if "%" in e or ":" in e:
        return "ipv6"
    if "/" in e or re.fullmatch(r"[0-9.]+", e):
        return "net"
    if re.fullmatch(r"[A-Za-z0-9.-]+", e):
        return "host"
    return "chars"


@dataclass(frozen=True)
class Allowed:
    """Наборы для таблицы. `tunnel4` — туннельные записи; `hosts` — имя → его адреса (пометки в файле
    таблицы); `bad` — имена, что не разрешились; `held` — из них стоят прежними адресами."""
    v4: list[str]
    v6: list[str]
    tunnel4: list[str]
    bad: list[str]
    hosts: dict[str, list[str]]
    held: list[str]


def _order(net: str) -> tuple[int, int, int]:
    """Порядок сетей имени в пометке: IPv4 раньше IPv6, внутри семейства — по адресу и длине."""
    n = ipaddress.ip_network(net)
    return n.version, int(n.network_address), n.prefixlen


def _inside(net: str, tunnel: Sequence[ipaddress.IPv4Network]) -> bool:
    try:
        n = ipaddress.ip_network(net, strict=False)
    except ValueError:
        return False
    return n.version == 4 and any(n.subnet_of(t) for t in tunnel if isinstance(n, ipaddress.IPv4Network))


def _nets(raw: Iterable[str]) -> list[str]:
    out: list[str] = []
    for ip in raw:
        try:
            out.append(str(ipaddress.ip_network(ip)))          # 203.0.113.9 → …/32, как CIDR
        except ValueError:
            continue
    return out


def _resolve_all(names: Sequence[str], resolve: Resolve) -> dict[str, list[str]]:
    """Адреса каждого имени; имена — разом. Отказ `resolve` — наверх, как и при вызове по одному."""
    if len(names) < 2:
        return {n: list(resolve(n)) for n in names}
    with ThreadPoolExecutor(max_workers=min(len(names), _WORKERS), thread_name_prefix="awg-fw-allow") as pool:
        return {n: list(got) for n, got in zip(names, pool.map(resolve, names))}


def _tunnel(v4: Iterable[str], tunnel: Sequence[ipaddress.IPv4Network]) -> list[str]:
    inner: list[str] = []
    for t in tunnel:
        inner.extend(noverlap(sorted({n for n in v4 if _inside(n, (t,))}, key=ipaddress.ip_network)))
    return sorted(dict.fromkeys(inner), key=ipaddress.ip_network)


def allowed(entries: Iterable[object], resolve: Resolve, held_hosts: Held, tunnel_nets: Sequence[str]) -> Allowed:
    """Наборы списка входа. Имя не разрешается (DNS молчит, а прежнего ответа нет — после перезапуска) —
    держим адреса, с которыми оно стоит в принятой таблице: иначе список из одних имён дал бы пустые
    наборы, и фильтр открыл бы вход всем. Удержанные адреса спрашиваются, только если неразрешившиеся
    имена есть. Запись не по форме — мимо, строкой журнала."""
    v4: list[str] = []
    v6: list[str] = []
    bad: list[str] = []
    hosts: dict[str, list[str]] = {}
    items: list[tuple[str, str]] = []
    for raw in entries:
        try:
            items.append(classify(raw))
        except ValueError as e:
            log.warning("firewall.ssh_allow: %s — пропущено", e)
    answers = _resolve_all(list(dict.fromkeys(val for kind, val in items if kind not in ("4", "6"))), resolve)
    for kind, val in items:
        if kind == "4":
            v4.append(val)
        elif kind == "6":
            v6.append(val)
        else:
            ips = answers[val]
            if not ips:
                bad.append(val)
                continue
            nets = _nets(ips)
            if not nets:
                continue
            # имя с адресами обоих семейств (A и AAAA): сети разных семейств между собой не сравниваются
            hosts[val] = sorted(set(nets), key=_order)
            for net in nets:
                (v4 if ":" not in net else v6).append(net)
    held: list[str] = []
    if bad:
        prev = held_hosts()
        for name in bad:
            nets = list(prev.get(name) or ())
            if not nets:
                continue
            held.append(name)
            hosts[name] = nets
            for net in nets:
                (v4 if ":" not in net else v6).append(net)
    if held:
        log.warning("firewall.ssh_allow: не разрешаются %s — держу прежние адреса из принятой таблицы",
                    ", ".join(held))
    tunnel = [ipaddress.IPv4Network(str(t), strict=False) for t in tunnel_nets]
    return Allowed(v4=noverlap(sorted(set(v4), key=ipaddress.ip_network)),
                   v6=noverlap(sorted(set(v6), key=ipaddress.ip_network)),
                   tunnel4=_tunnel(v4, tunnel), bad=bad, hosts=hosts, held=held)


__all__ = ["Allowed", "Held", "Resolve", "allowed", "shape"]
