"""Подставная таблица `filter` за программой `iptables` подставной системы (`FakeSystem`).

Что понимает программа (после `-w <с>` и `-t filter`): `-S` — вся таблица, как печатает
настоящий (политики строками `-P`, цепочки соседей строками `-N`, правила строками `-A` по
порядку); `-S FORWARD` — только цепочка; `-I FORWARD [<номер>] <спец>` — на место (без номера —
в начало); `-A FORWARD <спец>` — в конец; `-C`/`-D FORWARD <спец>` — найти / снять первое
совпадение (метка в кавычках и без — одно и то же; нет — код 1); `-D FORWARD <номер>` — снять по
номеру. Отказ (`fail`) — код и слова на вызовы названных действий (или на любой), пока не снят.
Тест видит цепочку FORWARD и правит таблицу руками (`Ipt`).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from typing import Any, Iterator, Mapping, Sequence

WORLD = "ipt_world.json"
HANDLER = "tests5.core.fw._ipt:handle"
LOCKED = "Another app is currently holding the xtables lock. Perhaps you want to use the -w option?\n"
BAD = "iptables: Bad rule (does a matching rule exist in that chain?).\n"


@contextlib.contextmanager
def _locked(state: dict[str, str]) -> Iterator[dict[str, Any]]:
    path = os.path.join(state["state"], WORLD)
    with open(path + ".lock", "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                world: dict[str, Any] = json.load(f)
        except FileNotFoundError:
            world = {"policy": "ACCEPT", "rules": [], "chains": {}, "fail": None, "calls": []}
        yield world
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(world, f)
        os.replace(path + ".tmp", path)


def _same(a: str, b: str) -> bool:
    return a.replace('"', "") == b.replace('"', "")


def _listing(world: dict[str, Any], whole: bool) -> str:
    out = []
    if whole:
        out += ["-P INPUT ACCEPT", f"-P FORWARD {world['policy']}", "-P OUTPUT ACCEPT"]
        out += [f"-N {name}" for name in world["chains"]]
    else:
        out.append(f"-P FORWARD {world['policy']}")
    out += [f"-A FORWARD {r}" for r in world["rules"]]
    if whole:
        out += [f"-A {name} {r}" for name, rules in world["chains"].items() for r in rules]
    return "".join(line + "\n" for line in out)


def handle(args: Sequence[str], stdin: bytes, state: dict[str, str]) -> tuple[str, str, int]:
    """Обработчик подставной программы `iptables` (`FakeSystem.program(handler=…)`)."""
    a = list(args)
    for opt in ("-w", "-t"):
        if opt in a:
            i = a.index(opt)
            del a[i:i + 2]
    with _locked(state) as world:
        world["calls"].append(a)
        fail = world["fail"]
        if fail and (not fail.get("ops") or a[0] in fail["ops"]):
            return "", fail["err"], int(fail["code"])
        op, chain = a[0], a[1] if len(a) > 1 else ""
        if op == "-S" and not chain:
            return _listing(world, True), "", 0
        if chain != "FORWARD":
            return "", "iptables: No chain/target/match by that name.\n", 1
        rules: list[str] = world["rules"]
        rest = a[2:]
        if op == "-S":
            return _listing(world, False), "", 0
        if op == "-I":
            at = 0
            if rest and rest[0].isdigit():
                at, rest = int(rest[0]) - 1, rest[1:]
            if at > len(rules):
                return "", "iptables: Index of insertion too big.\n", 1
            rules.insert(at, " ".join(rest))
        elif op == "-A":
            rules.append(" ".join(rest))
        elif op == "-D" and len(rest) == 1 and rest[0].isdigit():
            if not 0 < int(rest[0]) <= len(rules):
                return "", "iptables: Index of deletion too big.\n", 1
            del rules[int(rest[0]) - 1]
        elif op in ("-C", "-D"):
            spec = " ".join(rest)
            hit = next((i for i, r in enumerate(rules) if _same(r, spec)), None)
            if hit is None:
                return "", BAD, 1
            if op == "-D":
                del rules[hit]
        else:
            return "", f"iptables: unknown option {op}\n", 2
        return "", "", 0


class Ipt:
    """Таблица `filter` подставного хоста: политика и правила FORWARD, цепочки соседей, отказы,
    журнал вызовов."""

    def __init__(self, system: Any, policy: str = "ACCEPT", rules: Sequence[str] = (),
                 chains: Mapping[str, Sequence[str]] | None = None) -> None:
        self.state = {"state": str(system.state)}
        with _locked(self.state) as w:
            w["policy"], w["rules"] = policy, list(rules)
            w["chains"] = {k: list(v) for k, v in (chains or {}).items()}
        system.program("iptables", handler=HANDLER, state=self.state)

    def _world(self) -> dict[str, Any]:
        with _locked(self.state) as w:
            return json.loads(json.dumps(w))

    def rules(self) -> list[str]:
        return list(self._world()["rules"])

    def calls(self) -> list[list[str]]:
        return list(self._world()["calls"])

    def inserts(self) -> list[list[str]]:
        """Вызовы, менявшие цепочку FORWARD (`-I`, `-A`, `-D`)."""
        return [c for c in self.calls() if c[:1] in (["-I"], ["-A"], ["-D"])]

    def set(self, *, policy: str | None = None, rules: Sequence[str] | None = None) -> None:
        """Руки снаружи: чужой файервол сменил политику или переписал цепочку."""
        with _locked(self.state) as w:
            if policy is not None:
                w["policy"] = policy
            if rules is not None:
                w["rules"] = list(rules)

    def fail(self, code: int = 4, err: str = LOCKED, ops: Sequence[str] = ()) -> None:
        """Отказ на вызовы действий `ops` (`-I`, `-D`, `-S` …); пусто — на любой."""
        with _locked(self.state) as w:
            w["fail"] = {"code": code, "err": err, "ops": list(ops)}

    def heal(self) -> None:
        with _locked(self.state) as w:
            w["fail"] = None


__all__ = ["Ipt", "HANDLER", "LOCKED", "handle"]
