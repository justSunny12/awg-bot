"""Что таблица в ядре сделает с новым соединением: проход по цепочке подставного ядра nft
(`_nft.Nft`) так, как его прошло бы ядро, — для проверок по смыслу правил, а не по тексту.

Пакет — новое соединение TCP или UDP: адрес источника, порт назначения, входной интерфейс,
семейство. Правило совпадает, если совпали все его условия; условие, которого проход не
понимает, — правило не совпало (и это видно в `Walk.unknown`: тест, которому важно, может
проверить, что непонятых правил на пути не было). Вердикты: `accept`, `drop`, `reject`,
`jump`/`goto`, `return`; дошли до конца базовой цепочки — её политика.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Any

from tests5.core.fw._nftscript import items, unquote, words


@dataclass(frozen=True)
class Packet:
    src: str
    dport: int
    iif: str = "eth0"
    proto: str = "tcp"

    @property
    def family(self) -> int:
        return ipaddress.ip_address(self.src).version


@dataclass
class Walk:
    verdict: str = ""
    rule: str = ""                 # правило, давшее вердикт («policy» — политика цепочки)
    unknown: list[str] = field(default_factory=list)


def _in_set(table: dict[str, Any], ref: str, value: str) -> bool:
    s = table["sets"].get(ref[1:])
    if s is None:
        return False
    return any(_addr_in(value, e) for e in s["elems"])


def _addr_in(value: str, elem: str) -> bool:
    try:
        addr = ipaddress.ip_address(value)
        if "-" in elem:
            lo, hi = (ipaddress.ip_address(x) for x in elem.split("-", 1))
            return lo <= addr <= hi
        return addr in ipaddress.ip_network(elem, strict=False)
    except (ValueError, TypeError):
        return False


def _ports(word: str, table: dict[str, Any]) -> set[int] | None:
    if word.startswith("@"):
        s = table["sets"].get(word[1:])
        return None if s is None else {int(e) for e in s["elems"] if e.isdigit()}
    if word.startswith("{"):
        return {int(x) for x in items(word[1:-1]) if x.isdigit()}
    return {int(word)} if word.isdigit() else None


def _match(w: list[str], i: int, p: Packet, table: dict[str, Any]) -> tuple[bool | None, int]:
    """Условие с позиции `i`: (совпало, следующая позиция); `None` — условие непонятно."""
    t = w[i]
    neg = False

    def value_at(j: int) -> tuple[str, int, bool]:
        if j < len(w) and w[j] in ("==", "!="):
            return w[j + 1], j + 2, w[j] == "!="
        return w[j], j + 1, False

    if t in ("ip", "ip6") and i + 1 < len(w) and w[i + 1] in ("saddr", "daddr"):
        v, j, neg = value_at(i + 2)
        if (p.family == 4) != (t == "ip"):
            return False, j
        if w[i + 1] == "daddr":
            return None, j
        if v.startswith("@"):
            ok = _in_set(table, v, p.src)
        elif v.startswith("{"):
            ok = any(_addr_in(p.src, x) for x in items(v[1:-1]))
        else:
            ok = _addr_in(p.src, v)
        return ok != neg, j
    if t in ("tcp", "udp", "th") and i + 1 < len(w) and w[i + 1] in ("dport", "sport"):
        v, j, neg = value_at(i + 2)
        if w[i + 1] == "sport":
            return None, j
        if t != "th" and t != p.proto:
            return False, j
        ports = _ports(v, table)
        if ports is None:
            return None, j
        return (p.dport in ports) != neg, j
    if t == "ct" and w[i + 1:i + 2] == ["state"]:
        v, j, neg = value_at(i + 2)
        return ("new" in v.split(",")) != neg, j
    if t in ("iifname", "iif") or (t == "meta" and w[i + 1:i + 2] in (["iifname"], ["iif"])):
        k = i + 2 if t == "meta" else i + 1
        v, j, neg = value_at(k)
        if v.startswith("{"):
            ok = p.iif in [unquote(x) for x in items(v[1:-1])]
        elif v.startswith("@"):
            s = table["sets"].get(v[1:])
            ok = s is not None and p.iif in [unquote(e) for e in s["elems"]]
        else:
            ok = p.iif == unquote(v)
        return ok != neg, j
    if t == "meta" and w[i + 1:i + 2] in (["nfproto"], ["l4proto"]):
        v, j, neg = value_at(i + 2)
        if w[i + 1] == "nfproto":
            ok = v == ("ipv4" if p.family == 4 else "ipv6")
        else:
            ok = p.proto in ([unquote(x) for x in items(v[1:-1])] if v.startswith("{") else [v])
        return ok != neg, j
    if t == "ip" and w[i + 1:i + 2] == ["protocol"]:
        v, j, neg = value_at(i + 2)
        return (p.family == 4 and p.proto == v) != neg, j
    return None, i + 1


def walk(table: dict[str, Any], chain: str, p: Packet, *, depth: int = 0) -> Walk:
    """Вердикт цепочки `chain` таблицы модели для пакета `p`."""
    result = Walk()
    c = table["chains"][chain]
    for rule in c["rules"]:
        w = words(rule)
        i = 0
        matched = True
        verdict = ""
        target = ""
        while i < len(w):
            t = w[i]
            if t in ("accept", "drop", "reject", "return"):
                verdict = t
                break
            if t in ("jump", "goto"):
                verdict, target = t, w[i + 1]
                break
            if t in ("counter", "log", "notrack"):
                i += 1
                if t == "counter" and w[i:i + 1] == ["packets"]:
                    i += 4
                continue
            if t in ("comment",):
                i += 2
                continue
            ok, i = _match(w, i, p, table)
            if ok is None:
                result.unknown.append(rule)
                matched = False
                break
            if not ok:
                matched = False
                break
        if not matched or not verdict:
            continue
        if verdict in ("jump", "goto"):
            inner = walk(table, target, p, depth=depth + 1)
            result.unknown += inner.unknown
            if inner.verdict in ("accept", "drop", "reject"):
                inner.unknown = result.unknown
                return inner
            if verdict == "goto":
                break
            continue
        if verdict == "return":
            break
        result.verdict, result.rule = verdict, rule
        return result
    if depth == 0:
        result.verdict, result.rule = (c.get("policy") or "accept"), "policy"
    return result


def input_chain(table: dict[str, Any]) -> str:
    """Имя базовой цепочки входа (`hook input`); одна."""
    found = [n for n, c in table["chains"].items() if c.get("hook") == "input"]
    assert len(found) == 1, f"базовых цепочек входа не одна: {found}"
    return found[0]


def verdict(table: dict[str, Any], p: Packet) -> str:
    return walk(table, input_chain(table), p).verdict


__all__ = ["Packet", "Walk", "walk", "input_chain", "verdict"]
