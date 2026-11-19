"""nets.py — чистые правила адресов SSH-доступа шлюза: форма записи списка, схлопывание пересечений внутри
семейства, туннельные записи, локальные диапазоны IPv6.

Пересечения схлопываются, а не отвергаются: nft не примет набор с пересекающимися интервалами, и после
перезагрузки обвязки не было бы вовсе. Адрес и сеть разных семейств между собой не сравниваются.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Iterable, Sequence

from awgbot.agent.firewall.model import EntryShape
from awgbot.common.nets import classify

LOCAL6: Final = ("fe80::/10", "fc00::/7")        # локальные диапазоны IPv6 — в `lan6` всегда
# меток имени длиннее (или пустых) резолвер не примет вовсе — отказ кодека, а не «имени нет»
LABEL_MAX: Final = 63

Net = ipaddress.IPv4Network | ipaddress.IPv6Network


def bare(net: str) -> str:
    """Одиночный адрес — без маски (/32, /128), сеть — как есть: так запись читается и так её печатает nft."""
    try:
        n = ipaddress.ip_network(str(net), strict=False)
    except ValueError:
        return str(net)
    return str(n.network_address) if n.prefixlen == n.max_prefixlen else str(n)


def labels_ok(name: str) -> bool:
    """Метки имени (между точками; одна точка в конце — корень) — от 1 до `LABEL_MAX` знаков."""
    labels = name[:-1].split(".") if name.endswith(".") else name.split(".")
    return all(1 <= len(label) <= LABEL_MAX for label in labels)


def shape(entry: object) -> EntryShape | None:
    """Чем запись не адрес, не сеть и не имя; `None` — запись по форме (IPv4, IPv6, имя). Имя с пустой меткой или
    меткой длиннее `LABEL_MAX` — не по форме (`host`): разрешить его нельзя."""
    try:
        kind, val = classify(entry)
    except ValueError:
        pass
    else:
        return "host" if kind == "host" and not labels_ok(val) else None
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


def norm(entry: str) -> str:
    """Запись по форме — в записанный вид: сеть без битов хоста, адрес без маски, имя строчными."""
    kind, val = classify(entry)
    return val if kind == "host" else bare(val)


def is_literal(entry: str) -> bool:
    try:
        ipaddress.ip_network(str(entry), strict=False)
        return True
    except ValueError:
        return False


def _nets(entries: Iterable[str]) -> list[Net]:
    out: list[Net] = []
    for e in entries:
        try:
            out.append(ipaddress.ip_network(str(e), strict=False))
        except ValueError:
            continue
    return out


def collapse(entries: Iterable[str]) -> list[str]:
    """Пересекающиеся и смежные сети схлопнуты внутри семейства; не адреса пропускаются."""
    nets = _nets(entries)
    four = [n for n in nets if isinstance(n, ipaddress.IPv4Network)]
    six = [n for n in nets if isinstance(n, ipaddress.IPv6Network)]
    return ([bare(str(n)) for n in ipaddress.collapse_addresses(four)]
            + [bare(str(n)) for n in ipaddress.collapse_addresses(six)])


def merge(entries: Sequence[str]) -> list[str]:
    """Список входа без пересечений: имена — как есть, поглощённые записи уходят, порядок — как ввели; новая
    покрывающая сеть (две смежные /25 → /24) — в конце."""
    literal = [e for e in entries if is_literal(e)]
    kept = collapse(literal)
    out: list[str] = []
    for e in entries:
        if not is_literal(e):
            if e not in out:
                out.append(e)
        elif e in kept and e not in out:
            out.append(e)
    for k in kept:
        if k not in out:
            out.append(k)
    return out


def overlaps(entry: str, others: Iterable[str]) -> bool:
    """Пересекается ли `entry` с какой-нибудь сетью из `others` того же семейства."""
    try:
        net = ipaddress.ip_network(str(entry), strict=False)
    except ValueError:
        return False
    for o in _nets(others):
        if isinstance(net, ipaddress.IPv4Network) and isinstance(o, ipaddress.IPv4Network) and net.overlaps(o):
            return True
        if isinstance(net, ipaddress.IPv6Network) and isinstance(o, ipaddress.IPv6Network) and net.overlaps(o):
            return True
    return False


def inside(entry: str, tunnel: Sequence[str]) -> bool:
    """Запись IPv4 лежит целиком внутри одной из подсетей туннеля (сеть, лишь содержащая подсеть туннеля,
    туннельной не считается — иначе «открыть всем снаружи» тихо открыло бы и туннель)."""
    try:
        n = ipaddress.ip_network(str(entry), strict=False)
    except ValueError:
        return False
    if not isinstance(n, ipaddress.IPv4Network):
        return False
    return any(isinstance(t, ipaddress.IPv4Network) and n.subnet_of(t) for t in _nets(tunnel))


def net_of(ifaddr: str) -> str | None:
    """Сеть адреса интерфейса («10.0.0.2/30» → «10.0.0.0/30»); не адрес — `None`."""
    try:
        return str(ipaddress.ip_interface(str(ifaddr)).network)
    except ValueError:
        return None


def v4(addrs: Iterable[str]) -> list[str]:
    return [bare(a) for a in addrs if _version(a) == 4]


def v6(addrs: Iterable[str]) -> list[str]:
    return [bare(a) for a in addrs if _version(a) == 6]


def _version(a: str) -> int:
    try:
        return ipaddress.ip_network(str(a), strict=False).version
    except ValueError:
        return 0


__all__ = ["LABEL_MAX", "LOCAL6", "bare", "collapse", "inside", "is_literal", "labels_ok", "merge", "net_of", "norm",
           "overlaps", "shape", "v4", "v6"]
