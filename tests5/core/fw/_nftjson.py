"""Печать подставного ядра nft (`_nft.py`) так, как печатает настоящий: JSON (`nft -j list …`)
и текст (`nft list …`). Правило текстом переводится в выражения (`match`, `counter`,
`masquerade`, `dnat`, `jump`, `mangle`, …) той формы, что у libnftables.

Только стандартная библиотека: модуль исполняется и в процессе подставной программы.
"""
from __future__ import annotations

import ipaddress
import json
from typing import Any

from tests5.core.fw._nftscript import items, unquote, words

META = {"iifname", "oifname", "iif", "oif", "mark", "nfproto", "l4proto", "skuid", "skgid", "protocol"}
PAYLOAD = {"ip": {"saddr", "daddr", "protocol"}, "ip6": {"saddr", "daddr", "nexthdr"},
           "tcp": {"dport", "sport", "flags"}, "udp": {"dport", "sport"}, "th": {"dport", "sport"}}
VERDICTS = {"accept", "drop", "return", "continue", "reject", "queue"}
METAINFO = {"metainfo": {"version": "1.1.1", "release_name": "Commodore Bullmoose #2", "json_schema_version": 1}}


def value(word: str) -> Any:
    """Значение правого края сравнения: набор, сеть, адрес, число, строка."""
    w = word.strip()
    if w.startswith("{") and w.endswith("}"):
        return {"set": [value(x) for x in items(w[1:-1])]}
    if w.startswith("@"):
        return w
    if w.startswith('"'):
        return unquote(w)
    if w.isdigit():
        return int(w)
    if w.startswith("0x"):
        try:
            return int(w, 16)
        except ValueError:
            return w
    if "/" in w:
        try:
            net = ipaddress.ip_network(w, strict=False)
        except ValueError:
            return w
        if net.prefixlen == net.max_prefixlen:
            return str(net.network_address)
        return {"prefix": {"addr": str(net.network_address), "len": net.prefixlen}}
    if "-" in w and not w.startswith("-"):
        lo, hi = w.split("-", 1)
        try:
            return {"range": [str(ipaddress.ip_address(lo)), str(ipaddress.ip_address(hi))]}
        except ValueError:
            return w
    return w


def _match(left: Any, right: Any, op: str = "==") -> dict[str, Any]:
    if isinstance(right, dict) and "set" in right and op == "==":
        op = "in" if not isinstance(left, dict) or "ct" not in left else op
    return {"match": {"op": op, "left": left, "right": right}}


def expr(rule: str) -> list[dict[str, Any]]:
    """Выражения правила. Слов, которых модель не знает, в ответе нет (как будто их не было)."""
    w = words(rule)
    out: list[dict[str, Any]] = []
    i = 0

    def take_op() -> str:
        nonlocal i
        if i < len(w) and w[i] in ("==", "!=", "<", ">", "<=", ">="):
            i += 1
            return w[i - 1]
        return "=="

    while i < len(w):
        t = w[i]
        if t in PAYLOAD and i + 1 < len(w) and w[i + 1] in PAYLOAD[t]:
            field = w[i + 1]
            i += 2
            if t == "tcp" and field == "flags":       # tcp flags syn / syn,rst
                i += 3 if i + 1 < len(w) and w[i + 1] == "/" else 1
                out.append(_match({"&": [{"payload": {"protocol": "tcp", "field": "flags"}}, ["syn", "rst"]]},
                                  "syn"))
                continue
            if i < len(w) and w[i] == "map":           # ip saddr map @m (счётчик по карте)
                out.append({"counter": {"map": {"key": {"payload": {"protocol": t, "field": field}},
                                                "data": w[i + 1]}}})
                i += 2
                continue
            op = take_op()
            out.append(_match({"payload": {"protocol": t, "field": field}}, value(w[i]), op))
            i += 1
        elif t == "meta" and i + 1 < len(w) and w[i + 1] in META:
            key = w[i + 1]
            i += 2
            if i < len(w) and w[i] == "set":
                i += 1
                if w[i:i + 4][:2] == ["meta", "mark"] and len(w) > i + 3 and w[i + 2] == "or":
                    out.append({"mangle": {"key": {"meta": {"key": key}},
                                           "value": {"|": [{"meta": {"key": "mark"}}, value(w[i + 3])]}}})
                    i += 4
                else:
                    out.append({"mangle": {"key": {"meta": {"key": key}}, "value": value(w[i])}})
                    i += 1
                continue
            op = take_op()
            out.append(_match({"meta": {"key": key}}, value(w[i]), op))
            i += 1
        elif t in META and t not in ("protocol",):
            i += 1
            op = take_op()
            out.append(_match({"meta": {"key": t}}, value(w[i]), op))
            i += 1
        elif t == "ct" and i + 1 < len(w):
            key = w[i + 1]
            i += 2
            op = take_op()
            right = w[i].split(",")
            out.append({"match": {"op": "in" if op == "==" else op, "left": {"ct": {"key": key}},
                                  "right": right[0] if len(right) == 1 else right}})
            i += 1
        elif t == "fib":
            i += 1
            while i < len(w) and w[i] not in VERDICTS and w[i] not in ("counter",):
                i += 1
        elif t == "counter":
            i += 1
            if i < len(w) and w[i] == "name":
                out.append({"counter": unquote(w[i + 1])})
                i += 2
                continue
            packets = bytes_ = 0
            if i + 3 < len(w) and w[i] == "packets" and w[i + 2] == "bytes":
                packets, bytes_ = int(w[i + 1]), int(w[i + 3])
                i += 4
            out.append({"counter": {"packets": packets, "bytes": bytes_}})
        elif t == "masquerade":
            out.append({"masquerade": None})
            i += 1
        elif t in ("dnat", "snat"):
            i += 1
            fam = None
            if i < len(w) and w[i] in ("ip", "ip6"):
                fam = w[i]
                i += 1
            if i < len(w) and w[i] == "to":
                i += 1
            target = w[i] if i < len(w) else ""
            i += 1
            addr, _, port = target.rpartition(":") if target.count(":") == 1 else (target, "", "")
            item: dict[str, Any] = {"addr": addr or target}
            if fam:
                item["family"] = fam
            if port:
                item["port"] = int(port) if port.isdigit() else port
            out.append({t: item})
        elif t in ("jump", "goto"):
            out.append({t: {"target": w[i + 1]}})
            i += 2
        elif t in VERDICTS:
            out.append({t: None})
            i += 1
        elif t == "tcp" and w[i + 1:i + 3] == ["option", "maxseg"]:
            out.append({"mangle": {"key": {"tcp option": {"name": "maxseg", "field": "size"}},
                                   "value": {"rt": {"key": "mtu"}}}})
            i += 7 if w[i + 3:i + 7] == ["size", "set", "rt", "mtu"] else 3
        elif t == "notrack":
            out.append({"notrack": None})
            i += 1
        else:
            i += 1
    return out


def _elem(set_type: str, e: str, counted: dict[str, int], timeout: bool) -> Any:
    v: Any
    if "ifname" in set_type or "string" in set_type:
        v = unquote(e)
    elif "inet_service" in set_type and e.isdigit():
        v = int(e)
    else:
        v = value(e)
    if e in counted or timeout:
        item: dict[str, Any] = {"val": v}
        if timeout:
            item.update(timeout=600, expires=300)
        if e in counted:
            item["counter"] = {"packets": counted[e], "bytes": counted[e] * 100}
        return {"elem": item}
    return v


def set_item(tname: str, name: str, s: dict[str, Any], *, terse: bool = False) -> dict[str, Any]:
    family, table = tname.split(" ", 1)
    kind = s["type"].replace("typeof ", "")
    item: dict[str, Any] = {"family": family, "name": name, "table": table, "type": kind, "handle": 0}
    if s.get("flags"):
        item["flags"] = list(s["flags"])
    if not terse and s["elems"]:
        item["elem"] = [_elem(kind, e, s.get("counted", {}), bool(s.get("timeout"))) for e in s["elems"]]
    return {"set": item}


def map_item(tname: str, name: str, m: dict[str, Any], *, terse: bool = False) -> dict[str, Any]:
    family, table = tname.split(" ", 1)
    item: dict[str, Any] = {"family": family, "name": name, "table": table, "type": m["type"], "handle": 0,
                            "map": m["data"]}
    if not terse and m["elems"]:
        item["elem"] = [[value(k), v] for k, v in m["elems"].items()]
    return {"map": item}


def chain_item(tname: str, name: str, c: dict[str, Any]) -> dict[str, Any]:
    family, table = tname.split(" ", 1)
    item: dict[str, Any] = {"family": family, "table": table, "name": name, "handle": 0}
    if c.get("hook"):
        prio: Any = c.get("prio") or "0"
        item.update(type=c.get("type") or "filter", hook=c["hook"],
                    prio=int(prio) if str(prio).lstrip("-").isdigit() else prio,
                    policy=c.get("policy") or "accept")
    return {"chain": item}


def rule_items(tname: str, name: str, c: dict[str, Any]) -> list[dict[str, Any]]:
    family, table = tname.split(" ", 1)
    return [{"rule": {"family": family, "table": table, "chain": name, "handle": 0, "expr": expr(r)}}
            for r in c["rules"]]


def table_items(tname: str, t: dict[str, Any], *, terse: bool = False) -> list[dict[str, Any]]:
    family, table = tname.split(" ", 1)
    out: list[dict[str, Any]] = [{"table": {"family": family, "name": table, "handle": t["handle"]}}]
    for name, value_ in t["counters"].items():
        out.append({"counter": {"family": family, "name": name, "table": table, "handle": 0,
                                "packets": value_ // 100, "bytes": value_}})
    out += [set_item(tname, n, s, terse=terse) for n, s in t["sets"].items()]
    out += [map_item(tname, n, m, terse=terse) for n, m in t["maps"].items()]
    out += [chain_item(tname, n, c) for n, c in t["chains"].items()]
    for n, c in t["chains"].items():
        out += rule_items(tname, n, c)
    return _numbered(out)


def _numbered(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for n, item in enumerate(found, 1):
        body = next(iter(item.values()))
        if isinstance(body, dict) and "handle" in body and not body["handle"]:
            body["handle"] = n
    return found


def doc(found: list[dict[str, Any]]) -> str:
    return json.dumps({"nftables": [METAINFO, *found]})


def text(tname: str, t: dict[str, Any], *, terse: bool = False) -> str:
    """Таблица текстом — как `nft list table`."""
    lines = [f"table {tname} {{"]
    for name, value_ in t["counters"].items():
        lines += [f"\tcounter {name} {{", f"\t\tpackets {value_ // 100} bytes {value_}", "\t}"]
    for name, s in t["sets"].items():
        lines += [f"\tset {name} {{", f"\t\ttype {s['type']}"]
        if s.get("flags"):
            lines.append("\t\tflags " + ",".join(s["flags"]))
        if s["elems"] and not terse:
            lines.append("\t\telements = { " + ", ".join(s["elems"]) + " }")
        lines.append("\t}")
    for name, m in t["maps"].items():
        lines += [f"\tmap {name} {{", f"\t\ttype {m['type']} : {m['data']}"]
        if m["elems"] and not terse:
            lines.append("\t\telements = { " + ", ".join(f'{k} : "{v}"' for k, v in m["elems"].items()) + " }")
        lines.append("\t}")
    for name, c in t["chains"].items():
        lines.append(f"\tchain {name} {{")
        if c.get("hook"):
            lines.append(f"\t\ttype {c.get('type') or 'filter'} hook {c['hook']} priority {c.get('prio') or 0}; "
                         f"policy {c.get('policy') or 'accept'};")
        lines += [f"\t\t{r}" for r in c["rules"]]
        lines.append("\t}")
    lines.append("}")
    return "\n".join(lines) + "\n"


__all__ = ["value", "expr", "set_item", "map_item", "chain_item", "rule_items", "table_items", "doc", "text"]
