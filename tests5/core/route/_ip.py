"""Подставная политика маршрутизации за программой `ip` подставной системы: правила
(`ip rule`), маршруты по таблицам (`ip route`), интерфейсы и их адреса (`ip link`, `ip addr`).

Модель — файл `ip_world.json` в каталоге состояния системы; ответ считает обработчик
`handle`. Печатает так, как iproute2 6.x: с `-j` — JSON (`priority`, `src`, `fwmark`/`fwmask`,
`iif`, `table` строкой у правил; `dst`, `dev`, `gateway`, `scope`, `protocol`, `flags` у
маршрутов), без `-j` — строками. Маршрут в интерфейс, которого нет, ядро не принимает; таблица,
куда ничего не клали, — «FIB table does not exist»; `table all` — маршруты всех таблиц подряд, у каждой, кроме
основной, — поле `table`; `ip rule del` несуществующего — код 2.

Сторона теста — `Ip`: интерфейсы (`link`), маршруты основной таблицы (`route`), правила и
маршруты, что поставило тело (`rules`, `table_routes`), отказы (`fail`).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from typing import Any, Iterator, Sequence

WORLD = "ip_world.json"
HANDLER = "tests5.core.route._ip:handle"
MAIN = "254"


@contextlib.contextmanager
def _locked(state: dict[str, str]) -> Iterator[dict[str, Any]]:
    path = os.path.join(state["state"], WORLD)
    with open(path + ".lock", "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                world: dict[str, Any] = json.load(f)
        except FileNotFoundError:
            world = {"links": {}, "rules": [], "routes": {}, "fail": [], "pref": 32000, "calls": []}
        yield world
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(world, f)
        os.replace(path + ".tmp", path)


def _opts(args: Sequence[str]) -> tuple[set[str], list[str]]:
    flags: set[str] = set()
    rest = list(args)
    while rest and rest[0].startswith("-"):
        a = rest.pop(0)
        if a in ("-j", "-json", "--json"):
            flags.add("json")
        elif a in ("-4", "-6"):
            flags.add(a)
        elif a in ("-d", "-details", "-s", "-o", "-oneline", "-p", "-pretty", "-br", "-c"):
            continue
        elif a in ("-V", "-Version"):
            flags.add("version")
        else:
            flags.add(a)
    return flags, rest


def _rule_of(a: list[str]) -> dict[str, Any]:
    keys = {"lookup": "table", "table": "table", "from": "src", "iif": "iif", "iifname": "iif", "to": "dst",
            "oif": "oif"}
    r: dict[str, Any] = {}
    for k, v in zip(a[::2], a[1::2]):
        if k in ("pref", "priority", "preference"):
            r["priority"] = int(v)
        elif k == "fwmark":
            mark, _, mask = v.partition("/")
            r["fwmark"] = hex(int(mark, 0))
            if mask:
                r["fwmask"] = hex(int(mask, 0))
        elif k in keys:
            r[keys[k]] = v
    return r


def _route_line(r: dict[str, Any]) -> str:
    s = r["dst"]
    if r.get("gateway"):
        s += f" via {r['gateway']}"
    s += f" dev {r['dev']}"
    if r.get("protocol"):
        s += f" proto {r['protocol']}"
    if r.get("scope"):
        s += f" scope {r['scope']}"
    return s


def _rule_line(r: dict[str, Any]) -> str:
    s = f"{r['priority']}:\tfrom {r.get('src', 'all')}"
    if "fwmark" in r:
        s += f" fwmark {r['fwmark']}" + (f"/{r['fwmask']}" if "fwmask" in r else "")
    if "iif" in r:
        s += f" iif {r['iif']}"
    return s + f" lookup {r['table']}"


def _fail(world: dict[str, Any], command: str) -> tuple[int, str] | None:
    for f in world["fail"]:
        if f["match"] in command:
            return int(f["code"]), str(f["err"])
    return None


def handle(args: Sequence[str], stdin: bytes, state: dict[str, str]) -> tuple[str, str, int]:
    flags, a = _opts(args)
    as_json = "json" in flags
    with _locked(state) as w:
        command = " ".join(args)
        w["calls"].append(command)
        if "version" in flags:
            return "ip utility, iproute2-6.1.0, libbpf 1.1.0\n", "", 0
        failed = _fail(w, command)
        if failed is not None:
            return "", failed[1], failed[0]
        fam6 = "-6" in flags
        if not a:
            return "", "Usage: ip ...\n", 255
        obj, verb, rest = a[0], (a[1] if len(a) > 1 else "show"), a[2:]
        if obj in ("rule", "ru"):
            rules = w["rules6"] if fam6 and "rules6" in w else ([] if fam6 else w["rules"])
            if verb in ("show", "list", "ls"):
                return (json.dumps(rules) if as_json else "".join(_rule_line(r) + "\n" for r in rules)), "", 0
            r = _rule_of(rest)
            if verb == "add":
                if "priority" not in r:
                    w["pref"] -= 1
                    r["priority"] = w["pref"]
                r.setdefault("src", "all")
                w["rules"].append(r)
                return "", "", 0
            if verb in ("del", "delete"):
                for have in w["rules"]:
                    if all(str(have.get(k)) == str(v) for k, v in r.items()):
                        w["rules"].remove(have)
                        return "", "", 0
                return "", "RTNETLINK answers: No such file or directory\n", 2
        if obj in ("route", "r", "ro"):
            table = rest[rest.index("table") + 1] if "table" in rest else MAIN
            table = MAIN if table == "main" else table
            key = ("6:" if fam6 else "") + table
            if verb in ("show", "list", "ls") and table == "all":
                words = [x for x in rest if x not in ("table", "all")]
                every = [r if t == MAIN else {**r, "table": t} for t, held in w["routes"].items() if ":" not in t
                         for r in held if not words or r["dst"] == words[0]]
                if not as_json or not fam6 and "-4" not in flags:
                    return "", "ip: подставная модель знает table all только с -j -4\n", 255
                return json.dumps(every), "", 0
            if verb in ("show", "list", "ls"):
                if key not in w["routes"]:
                    if table == MAIN:
                        return ("[]" if as_json else ""), "", 0
                    return "", "Error: ipv4: FIB table does not exist.\nDump terminated\n", 2
                routes = list(w["routes"][key])
                words = [x for x in rest if x not in ("table", table)]
                if "dev" in words:
                    dev = words[words.index("dev") + 1]
                    if dev not in w["links"]:
                        return "", f'Cannot find device "{dev}"\n', 1
                    routes = [r for r in routes if r["dev"] == dev]
                    words = [x for x in words if x not in ("dev", dev)]
                if "scope" in words:
                    scope = words[words.index("scope") + 1]
                    routes = [r for r in routes if r.get("scope") == scope]
                    words = [x for x in words if x not in ("scope", scope)]
                if words:                      # ip route show <префикс | default>
                    routes = [r for r in routes if r["dst"] == words[0]]
                return (json.dumps(routes) if as_json else "".join(_route_line(r) + "\n" for r in routes)), "", 0
            if verb in ("replace", "add", "change"):
                dev = rest[rest.index("dev") + 1]
                if dev not in w["links"]:
                    return "", f'Cannot find device "{dev}"\n', 1
                dst = rest[0]
                r = {"dst": dst, "dev": dev, "flags": []}
                if "via" in rest:
                    r["gateway"] = rest[rest.index("via") + 1]
                held = w["routes"].setdefault(key, [])
                if verb == "add" and any(x["dst"] == dst for x in held):
                    return "", "RTNETLINK answers: File exists\n", 2
                w["routes"][key] = [x for x in held if x["dst"] != dst] + [r]
                return "", "", 0
            if verb == "flush":
                w["routes"].pop(key, None)
                return "", "", 0
            if verb in ("del", "delete"):
                held = w["routes"].get(key, [])
                kept = [x for x in held if x["dst"] != rest[0]]
                if len(kept) == len(held):
                    return "", "RTNETLINK answers: No such process\n", 2
                w["routes"][key] = kept
                return "", "", 0
        if obj in ("link", "l"):
            dev = rest[-1] if rest else ""
            if rest and rest[0] == "dev":
                dev = rest[1]
            if dev and dev not in w["links"]:
                return "", f'Device "{dev}" does not exist.\n', 1
            devs = [dev] if dev else list(w["links"])
            if as_json:
                return json.dumps([{"ifindex": i + 7, "ifname": d, "flags": ["UP", "LOWER_UP"], "mtu": 1420,
                                    "operstate": "UNKNOWN"} for i, d in enumerate(devs)]), "", 0
            return "".join(f"{i + 7}: {d}: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420 qdisc noqueue state UNKNOWN\n"
                           for i, d in enumerate(devs)), "", 0
        if obj in ("addr", "address", "a"):
            dev = rest[rest.index("dev") + 1] if "dev" in rest else (rest[0] if rest else "")
            if dev and dev not in w["links"]:
                return "", f'Device "{dev}" does not exist.\n', 1
            devs = [dev] if dev else list(w["links"])
            fam = "inet6" if fam6 else "inet"
            out = []
            for i, d in enumerate(devs):
                info = [{"family": fam, "local": c.split("/")[0], "prefixlen": int(c.split("/")[1]), "scope": "global"}
                        for c in w["links"][d] if (":" in c) == fam6]
                out.append({"ifindex": i + 7, "ifname": d, "addr_info": info})
            return json.dumps(out), "", 0
        return "", f"ip: подставная модель не знает команды {command}\n", 255


class Ip:
    """Политика маршрутизации подставной системы (ставит программу `ip`)."""

    def __init__(self, system: Any, *, links: Sequence[str] = ()) -> None:
        self.state = {"state": str(system.state), "root": str(system.root)}
        with _locked(self.state) as w:
            for name in links:
                w["links"].setdefault(name, [])
        system.program("ip", handler=HANDLER, state=self.state)

    def _get(self) -> dict[str, Any]:
        with _locked(self.state) as w:
            return json.loads(json.dumps(w))

    def link(self, name: str, *addrs: str) -> None:
        with _locked(self.state) as w:
            w["links"][name] = list(addrs)

    def unlink(self, name: str) -> None:
        with _locked(self.state) as w:
            w["links"].pop(name, None)

    def route(self, dst: str, dev: str, *, via: str | None = None, scope: str | None = None,
              table: str = MAIN, six: bool = False, protocol: str | None = None, **extra: Any) -> None:
        """Маршрут, который поставил кто-то другой (ядро, DHCP, генератор)."""
        r: dict[str, Any] = {"dst": dst, "dev": dev, "flags": []}
        if via:
            r["gateway"] = via
        if scope:
            r["scope"] = scope
        if protocol:
            r["protocol"] = protocol
        r.update(extra)
        with _locked(self.state) as w:
            w["routes"].setdefault(("6:" if six else "") + table, []).append(r)

    def rule(self, **r: Any) -> None:
        with _locked(self.state) as w:
            w["rules"].append(r)

    def fail(self, match: str, *, code: int = 2, err: str = "RTNETLINK answers: Operation not permitted\n") -> None:
        with _locked(self.state) as w:
            w["fail"].append({"match": match, "code": code, "err": err})

    def heal(self) -> None:
        with _locked(self.state) as w:
            w["fail"] = []

    def rules(self) -> list[dict[str, Any]]:
        return list(self._get()["rules"])

    def table_routes(self, table: int | str) -> list[dict[str, Any]] | None:
        found: list[dict[str, Any]] | None = self._get()["routes"].get(str(table))
        return found

    def default_dev(self, table: int | str) -> str | None:
        return next((r["dev"] for r in self.table_routes(table) or [] if r["dst"] == "default"), None)

    def calls(self) -> list[str]:
        return list(self._get()["calls"])

    def fwmark_tables(self) -> list[tuple[str, str]]:
        """Правила по метке коротко: («0x1» или «0x1/0x1», таблица)."""
        return [(r["fwmark"] + ("/" + r["fwmask"] if "fwmask" in r else ""), str(r["table"]))
                for r in self.rules() if "fwmark" in r]


__all__ = ["Ip", "HANDLER", "handle", "MAIN"]
