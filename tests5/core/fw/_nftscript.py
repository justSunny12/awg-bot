"""Разбор и исполнение текста nft для подставного ядра (`_nft.py`): скрипт целиком (`nft -f`)
и команда строкой аргументов (`nft add element …`) — одной транзакцией, как у настоящего.

Модель ядра — словарь «таблица → наборы, карты, счётчики, цепочки с правилами текстом».
Понимает обе формы, которыми пишут таблицы: блоком (`table inet T { set … chain … }`, обычно
после `table inet T` / `delete table inet T`) и командами (`add table`, `add set`, `flush set`,
`add element`, `add chain`, `add rule`, `delete …`). Отвергает (вся транзакция откатывается)
то, что отверг бы настоящий: правило на набор или переход в цепочку, которых нет; элемент не
того семейства в наборе адресов; пересечение интервалов; `delete`/`flush` того, чего нет;
`delete set` набора, на который ссылается правило; ключ карты, который уже есть.

Только стандартная библиотека: модуль исполняется и в процессе подставной программы.
"""
from __future__ import annotations

import copy
import ipaddress
import re
from typing import Any


class NftError(Exception):
    """Строка, которую настоящий nft отверг бы: вся операция откатывается."""


# ── лексика ──────────────────────────────────────────────────────────────────
def statements(text: str) -> list[str]:
    """Утверждения верхнего уровня: конец — перевод строки или `;` вне скобок и кавычек;
    комментарии `#` и продолжения строк `\\` сняты."""
    out: list[str] = []
    cur: list[str] = []
    depth = 0
    quote = False
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            cur.append(ch)
            if ch == '"':
                quote = False
        elif ch == '"':
            quote = True
            cur.append(ch)
        elif ch == "#":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif ch == "\\" and text[i + 1:i + 2] == "\n":
            cur.append(" ")
            i += 2
            continue
        elif ch == "{":
            depth += 1
            cur.append(ch)
        elif ch == "}":
            depth -= 1
            cur.append(ch)
        elif ch in "\n;" and depth == 0:
            s = "".join(cur).strip()
            if s:
                out.append(s)
            cur = []
        else:
            cur.append(ch if ch != "\n" else ("\n" if depth else " "))
        i += 1
    if depth != 0:
        raise NftError("syntax error, unbalanced braces")
    s = "".join(cur).strip()
    if s:
        out.append(s)
    return out


def words(text: str) -> list[str]:
    """Слова строки; группа `{ … }` и строка в кавычках — одним словом."""
    out: list[str] = []
    cur: list[str] = []
    depth = 0
    quote = False
    for ch in text:
        if quote:
            cur.append(ch)
            if ch == '"':
                quote = False
            continue
        if ch == '"':
            quote = True
            cur.append(ch)
        elif ch == "{":
            if depth == 0 and cur:
                out.append("".join(cur))
                cur = []
            depth += 1
            cur.append(ch)
        elif ch == "}":
            depth -= 1
            cur.append(ch)
            if depth == 0:
                out.append("".join(cur))
                cur = []
        elif ch.isspace() and depth == 0:
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def inner(group: str) -> str:
    group = group.strip()
    if not (group.startswith("{") and group.endswith("}")):
        raise NftError(f"syntax error, expected {{ … }}: {group!r}")
    return group[1:-1]


def items(body: str) -> list[str]:
    """Элементы перечня `a, b, c` (запятые вне вложенных скобок)."""
    out, cur, depth = [], [], 0
    for ch in body:
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur).strip())
    return [x for x in (" ".join(i.split()) for i in out) if x]


def unquote(word: str) -> str:
    return word[1:-1] if len(word) >= 2 and word[0] == word[-1] == '"' else word


# ── модель ───────────────────────────────────────────────────────────────────
def empty_table(handle: int) -> dict[str, Any]:
    return {"handle": handle, "sets": {}, "maps": {}, "counters": {}, "chains": {}}


def _table(world: dict[str, Any], family: str, name: str, *, create: bool = False) -> dict[str, Any]:
    key = f"{family} {name}"
    tables = world["tables"]
    if key not in tables:
        if not create:
            raise NftError(f"Could not process rule: No such file or directory (table {key})")
        world["handle"] = world.get("handle", 1) + 1
        tables[key] = empty_table(world["handle"])
    found: dict[str, Any] = tables[key]
    return found


def _family_of(set_type: str) -> int | None:
    if "ipv4_addr" in set_type:
        return 4
    if "ipv6_addr" in set_type:
        return 6
    return None


def _check_elem(set_type: str, elem: str) -> None:
    fam = _family_of(set_type)
    if fam is None or " . " in set_type:
        return
    key = elem.split(":", 1)[0].strip() if fam == 4 else elem.split(" : ", 1)[0].strip()
    key = key.split(" ", 1)[0]
    for part in key.split("-"):
        try:
            net = ipaddress.ip_network(part, strict=False)
        except ValueError:
            raise NftError(f"Could not resolve hostname / syntax error: {elem!r}") from None
        if net.version != fam:
            raise NftError(f"conflicting protocols specified / wrong address family: {elem!r}")


def _net_of(elem: str) -> Any:
    key = elem.split(" ", 1)[0]
    try:
        if "-" in key:
            lo, hi = key.split("-", 1)
            return (ipaddress.ip_address(lo), ipaddress.ip_address(hi))
        net = ipaddress.ip_network(key, strict=False)
        return (net.network_address, net.broadcast_address)
    except ValueError:
        return None


def _no_overlap(name: str, s: dict[str, Any]) -> None:
    if "interval" not in s["flags"] or s.get("auto_merge") or _family_of(s["type"]) is None:
        return
    spans = sorted(x for x in (_net_of(e) for e in s["elems"]) if x is not None)
    for (_lo1, hi1), (lo2, _hi2) in zip(spans, spans[1:]):
        if lo2 <= hi1:
            raise NftError(f"Could not process rule: File exists — conflicting intervals in set {name}")


def _add_elems(table: dict[str, Any], name: str, body: str) -> None:
    if name in table["sets"]:
        s = table["sets"][name]
        for e in items(body):
            _check_elem(s["type"], e)
            key = e.split(" ", 1)[0]
            if key not in [x.split(" ", 1)[0] for x in s["elems"]]:
                s["elems"].append(key)
        _no_overlap(name, s)
        return
    if name in table["maps"]:
        m = table["maps"][name]
        for e in items(body):
            k, _, v = e.partition(":")
            k, v = k.strip(), unquote(v.strip())
            if k in m["elems"]:
                raise NftError(f"Could not process rule: File exists ({name} {k})")
            if m["data"] == "counter" and v not in table["counters"]:
                raise NftError(f"Could not process rule: No such file or directory (counter {v})")
            m["elems"][k] = v
        return
    raise NftError(f"Could not process rule: No such file or directory (set {name})")


def _del_elems(table: dict[str, Any], name: str, body: str) -> None:
    if name in table["sets"]:
        s = table["sets"][name]
        for e in items(body):
            key = e.split(" ", 1)[0]
            if key not in s["elems"]:
                raise NftError(f"Could not process rule: No such file or directory ({name} {key})")
            s["elems"].remove(key)
        return
    if name in table["maps"]:
        for e in items(body):
            k = e.split(":", 1)[0].strip()
            if k not in table["maps"][name]["elems"]:
                raise NftError(f"Could not process rule: No such file or directory ({name} {k})")
            del table["maps"][name]["elems"][k]
        return
    raise NftError(f"Could not process rule: No such file or directory (set {name})")


def _set_block(table: dict[str, Any], name: str, body: str, *, is_map: bool) -> None:
    held = table["maps" if is_map else "sets"]
    s = held.get(name) or ({"type": "", "data": "", "elems": {}, "flags": []} if is_map
                           else {"type": "", "elems": [], "flags": [], "counted": {}, "timeout": False})
    held[name] = s
    pending: list[str] = []
    for st in statements(body):
        w = st.split()
        if w[0] == "type":
            text = st[len("type"):].strip()
            if is_map:
                k, _, d = text.partition(":")
                s["type"], s["data"] = k.strip(), d.strip()
            else:
                s["type"] = text
        elif w[0] == "typeof":
            s["type"] = st
        elif w[0] == "flags":
            s["flags"] = [f.strip() for f in st[len("flags"):].replace(" ", "").split(",") if f.strip()]
        elif w[0] == "elements":
            pending.append(inner(st.split("=", 1)[1]))
        elif w[0] == "auto-merge":
            s["auto_merge"] = True
        elif w[0] == "timeout":
            s["timeout"] = True
        # size, counter, policy, comment, gc-interval — на модель не влияют
    for body_ in pending:
        _add_elems(table, name, body_)


def _chain_block(table: dict[str, Any], name: str, body: str) -> None:
    c = table["chains"].setdefault(name, {"hook": None, "type": None, "prio": None, "policy": None, "rules": []})
    for st in statements(body):
        w = st.split()
        if w[0] == "type" and "hook" in w:
            c["type"], c["hook"] = w[1], w[w.index("hook") + 1]
            c["prio"] = " ".join(w[w.index("priority") + 1:]) if "priority" in w else None
        elif w[0] == "policy":
            c["policy"] = w[1]
        elif w[0] == "comment":
            continue
        else:
            c["rules"].append(" ".join(st.split()))


def _table_block(table: dict[str, Any], body: str) -> None:
    for st in statements(body):
        w = words(st)
        if w[0] in ("set", "map") and len(w) >= 3:
            _set_block(table, w[1], inner(w[2]), is_map=w[0] == "map")
        elif w[0] == "counter":
            table["counters"].setdefault(w[1], 0)
        elif w[0] == "chain":
            _chain_block(table, w[1], inner(w[2]) if len(w) > 2 else "")
        elif w[0] in ("flags", "comment"):
            continue
        else:
            raise NftError(f"syntax error, unexpected {w[0]!r} in table block")


def _command(world: dict[str, Any], st: str) -> None:
    w = words(st)
    verb = w[0]
    if verb == "table":
        w = ["add", *w]
        verb = "add"
    if verb == "flush" and w[1:2] == ["ruleset"]:
        world["tables"] = {}
        return
    if verb in ("define", "include"):
        raise NftError(f"syntax error: {verb} не ждали")
    if len(w) < 4:
        raise NftError(f"syntax error: {st!r}")
    obj, family, tname = w[1], w[2], w[3]
    if verb in ("add", "create") and obj == "table":
        t = _table(world, family, tname, create=True)
        if len(w) > 4:
            _table_block(t, inner(w[4]))
        return
    if verb in ("delete", "destroy") and obj == "table":
        key = f"{family} {tname}"
        if key not in world["tables"]:
            if verb == "destroy":
                return
            raise NftError(f"Could not process rule: No such file or directory (table {key})")
        del world["tables"][key]
        return
    t = _table(world, family, tname)
    if verb == "flush" and obj == "table":
        for s in t["sets"].values():
            s["elems"] = []
        for c in t["chains"].values():
            c["rules"] = []
        return
    name = w[4] if len(w) > 4 else ""
    rest = w[5:]
    if obj in ("set", "map") and verb in ("add", "create"):
        _set_block(t, name, inner(rest[0]) if rest else "", is_map=obj == "map")
    elif obj == "set" and verb == "flush":
        if name not in t["sets"] and name not in t["maps"]:
            raise NftError(f"Could not process rule: No such file or directory (set {name})")
        if name in t["sets"]:
            t["sets"][name]["elems"] = []
            t["sets"][name]["counted"] = {}
        else:
            t["maps"][name]["elems"] = {}
    elif obj in ("set", "map") and verb in ("delete", "destroy"):
        held = t["sets"] if name in t["sets"] else t["maps"]
        if name not in held:
            if verb == "destroy":
                return
            raise NftError(f"Could not process rule: No such file or directory (set {name})")
        if any(re.search(rf"@{re.escape(name)}\b", r) for c in t["chains"].values() for r in c["rules"]):
            raise NftError(f"Could not process rule: Device or resource busy (set {name})")
        del held[name]
    elif obj == "element" and verb == "add":
        _add_elems(t, name, inner(rest[0]))
    elif obj == "element" and verb in ("delete", "destroy"):
        _del_elems(t, name, inner(rest[0]))
    elif obj == "counter" and verb in ("add", "create"):
        t["counters"].setdefault(name, 0)
    elif obj == "counter" and verb == "delete":
        if name not in t["counters"]:
            raise NftError(f"Could not process rule: No such file or directory (counter {name})")
        if any(name in m["elems"].values() for m in t["maps"].values()):
            raise NftError(f"Could not process rule: Device or resource busy (counter {name})")
        del t["counters"][name]
    elif obj == "chain" and verb in ("add", "create"):
        _chain_block(t, name, inner(rest[0]) if rest else "")
    elif obj == "chain" and verb == "flush":
        if name not in t["chains"]:
            raise NftError(f"Could not process rule: No such file or directory (chain {name})")
        t["chains"][name]["rules"] = []
    elif obj == "chain" and verb in ("delete", "destroy"):
        if name not in t["chains"]:
            if verb == "destroy":
                return
            raise NftError(f"Could not process rule: No such file or directory (chain {name})")
        del t["chains"][name]
    elif obj == "rule" and verb in ("add", "insert"):
        if name not in t["chains"]:
            raise NftError(f"Could not process rule: No such file or directory (chain {name})")
        m = re.match(rf"^\s*{verb}\s+rule\s+\S+\s+\S+\s+\S+\s+(.*)$", st, re.S)
        rule = " ".join((m.group(1) if m else " ".join(rest)).split())
        if verb == "add":
            t["chains"][name]["rules"].append(rule)
        else:
            t["chains"][name]["rules"].insert(0, rule)
    else:
        raise NftError(f"syntax error: команды {verb} {obj} подставное ядро не знает")


def _references(world: dict[str, Any]) -> None:
    """После транзакции: правила ссылаются только на свои наборы и цепочки."""
    for key, t in world["tables"].items():
        for cname, c in t["chains"].items():
            for rule in c["rules"]:
                for ref in re.findall(r"@([A-Za-z_][A-Za-z0-9_]*)", rule):
                    if ref not in t["sets"] and ref not in t["maps"]:
                        raise NftError(f"Error: No such file or directory; set {ref} in {key} chain {cname}")
                for target in re.findall(r"\b(?:jump|goto)\s+([A-Za-z_][A-Za-z0-9_-]*)", rule):
                    if target not in t["chains"]:
                        raise NftError(f"Error: Could not process rule: No such file or directory (chain {target})")


def run(world: dict[str, Any], text: str) -> dict[str, Any]:
    """Исполнить текст над копией модели; ответ — новая модель (отказ — `NftError`)."""
    staged = copy.deepcopy(world)
    for st in statements(text):
        _command(staged, st)
    _references(staged)
    return staged


__all__ = ["NftError", "statements", "words", "inner", "items", "unquote", "empty_table", "run"]
