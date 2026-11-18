"""Подставное ядро nftables за программой `nft` подставной системы (`FakeSystem`).

Служба хоста запускает `nft` как настоящую программу; её ответ считает обработчик `handle`
над моделью ядра в файле состояния системы (`nft_world.json`). Что понимает программа:

- `nft [-c] -f <файл|->` — текст скрипта (`_nftscript.run`), одной транзакцией; `-c` —
  только проверка; путь файла — хоста (логический) или настоящий под корнем;
- `nft <команда>` строкой аргументов — то же одной командой (`add element …`, `delete table …`);
- `nft [-j] [-t] list table|set|map|chain|counter|tables|ruleset …` — JSON или текст той формы,
  что печатает настоящий; чего нет — код 1 со словами настоящего.

Тест видит и правит модель через `Nft`: какие тексты ядро получало (`loads` — и проверки, и
постановки, с исходом), что стоит сейчас (`tables`, `chain`, `set_elems`), руки снаружи
(`edit_set`, `count`, `drop_table`, `reboot`, `load` от имени администратора) и отказы ядра
(`fail` — проверка, постановка, чтение, по подстроке текста или команды).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from typing import Any, Iterator, Sequence

from tests5.core.fw import _nftjson as J
from tests5.core.fw import _nftscript as S

WORLD = "nft_world.json"
HANDLER = "tests5.core.fw._nft:handle"
NO_SUCH = "Error: No such file or directory\n"
SHORT = {"c": "check", "j": "json", "t": "terse", "a": "handle", "n": "numeric", "s": "stateless", "e": "echo",
         "y": "numeric-priority", "N": "reversedns", "p": "numeric-protocol", "T": "numeric-time"}
LONG = {"--check": "check", "--json": "json", "--terse": "terse", "--handle": "handle", "--numeric": "numeric",
        "--stateless": "stateless", "--echo": "echo"}


# ── состояние ────────────────────────────────────────────────────────────────
def _paths(state: dict[str, str]) -> tuple[str, str]:
    return os.path.join(state["state"], WORLD), os.path.join(state["state"], WORLD + ".lock")


@contextlib.contextmanager
def _locked(state: dict[str, str]) -> Iterator[dict[str, Any]]:
    path, lock = _paths(state)
    with open(lock, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                world: dict[str, Any] = json.load(f)
        except FileNotFoundError:
            world = {"tables": {}, "loads": [], "commands": [], "fail": [], "handle": 1}
        yield world
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(world, f)
        os.replace(tmp, path)


def _failure(world: dict[str, Any], when: str, subject: str) -> tuple[int, str] | None:
    for rule in world["fail"]:
        if rule["when"] not in (when, "any"):
            continue
        if rule["match"] and rule["match"] not in subject:
            continue
        if rule["times"] is not None:
            if rule["times"] <= 0:
                continue
            rule["times"] -= 1
        return int(rule["code"]), str(rule["err"])
    return None


# ── программа ────────────────────────────────────────────────────────────────
def _parse(args: Sequence[str]) -> tuple[set[str], str | None, list[str]]:
    flags: set[str] = set()
    file = None
    i = 0
    args = list(args)
    while i < len(args):
        a = args[i]
        if a in ("-f", "--file"):
            file = args[i + 1]
            i += 2
            continue
        if a.startswith("--file="):
            file = a.split("=", 1)[1]
        elif a in LONG:
            flags.add(LONG[a])
        elif a == "--":
            i += 1
            break
        elif a.startswith("-") and len(a) > 1 and not a.startswith("--") and all(ch in SHORT or ch == "f"
                                                                                for ch in a[1:]):
            letters = a[1:]
            for ch in letters:
                if ch == "f":
                    file = args[i + 1]
                    i += 1
                else:
                    flags.add(SHORT[ch])
        else:
            break
        i += 1
    return flags, file, args[i:]


def _read_file(state: dict[str, str], path: str, stdin: bytes) -> str | None:
    if path in ("-", "/dev/stdin"):
        return stdin.decode("utf-8")
    root = state["root"]
    for real in ((path,) if path.startswith(root + "/") else (root + path, path)):
        try:
            with open(real, encoding="utf-8") as f:
                return f.read()
        except OSError:
            continue
    return None


def _list(world: dict[str, Any], rest: list[str], flags: set[str]) -> tuple[str, str, int]:
    tables = world["tables"]
    terse = "terse" in flags
    obj = rest[1] if len(rest) > 1 else ""
    if obj in ("tables",):
        if "json" in flags:
            return J.doc([{"table": {"family": k.split()[0], "name": k.split()[1], "handle": t["handle"]}}
                          for k, t in tables.items()]), "", 0
        return "".join(f"table {k}\n" for k in tables), "", 0
    if obj == "ruleset":
        if "json" in flags:
            return J.doc([x for k, t in tables.items() for x in J.table_items(k, t, terse=terse)]), "", 0
        return "".join(J.text(k, t, terse=terse) for k, t in tables.items()), "", 0
    if len(rest) < 4:
        return "", "Error: syntax error\n", 1
    key = f"{rest[2]} {rest[3]}"
    t = tables.get(key)
    missing = NO_SUCH + f"list {obj} {key}{' ' + rest[4] if len(rest) > 4 else ''}\n"
    if t is None:
        return "", missing, 1
    if obj == "table":
        if "json" in flags:
            return J.doc(J.table_items(key, t, terse=terse)), "", 0
        return J.text(key, t, terse=terse), "", 0
    name = rest[4] if len(rest) > 4 else ""
    found: list[dict[str, Any]]
    if obj == "set" and name in t["sets"]:
        found = [J.set_item(key, name, t["sets"][name], terse=terse)]
    elif obj in ("map", "set") and name in t["maps"]:
        found = [J.map_item(key, name, t["maps"][name], terse=terse)]
    elif obj == "chain" and name in t["chains"]:
        found = [J.chain_item(key, name, t["chains"][name]), *J.rule_items(key, name, t["chains"][name])]
    elif obj == "counter" and name in t["counters"]:
        family, table = key.split(" ", 1)
        v = t["counters"][name]
        found = [{"counter": {"family": family, "name": name, "table": table, "handle": 1, "packets": v // 100,
                              "bytes": v}}]
    else:
        return "", missing, 1
    if "json" in flags:
        return J.doc(found), "", 0
    one = {"handle": t["handle"], "sets": {}, "maps": {}, "counters": {}, "chains": {}}
    for kind in ("sets", "maps", "chains", "counters"):
        if name in t[kind]:
            one[kind][name] = t[kind][name]
    return J.text(key, one, terse=terse), "", 0


def handle(args: Sequence[str], stdin: bytes, state: dict[str, str]) -> tuple[str, str, int]:
    """Обработчик подставной программы `nft` (`FakeSystem.program(handler=…)`)."""
    flags, file, rest = _parse(args)
    with _locked(state) as world:
        if file is not None:
            text = _read_file(state, file, stdin)
            entry: dict[str, Any] = {"argv": list(args), "text": text, "check": "check" in flags, "ok": False,
                                     "err": ""}
            world["loads"].append(entry)
            if text is None:
                entry["err"] = f"Error: Could not process rule: No such file or directory\n{file}\n"
                return "", entry["err"], 1
            failed = _failure(world, "check" if "check" in flags else "load", text)
            if failed is not None:
                entry["err"] = failed[1]
                return "", failed[1], failed[0]
            try:
                staged = S.run(world, text)
            except S.NftError as e:
                entry["err"] = f"/dev/stdin:1:1-1: Error: {e}\n"
                return "", entry["err"], 1
            entry["ok"] = True
            if "check" not in flags:
                world["tables"] = staged["tables"]
                world["handle"] = staged.get("handle", world["handle"])
            return "", "", 0
        command = " ".join(rest)
        if rest[:1] == ["list"]:
            failed = _failure(world, "list", command)
            if failed is not None:
                return "", failed[1], failed[0]
            return _list(world, rest, flags)
        if not rest or rest[:1] in (["-v"], ["--version"], ["-V"]):
            return "nftables v1.1.1 (Commodore Bullmoose #2)\n", "", 0
        entry = {"argv": list(args), "cmd": command, "check": "check" in flags, "ok": False}
        world["commands"].append(entry)
        failed = _failure(world, "check" if "check" in flags else "load", command)
        if failed is not None:
            return "", failed[1], failed[0]
        try:
            staged = S.run(world, command)
        except S.NftError as e:
            return "", f"Error: {e}\n{command}\n", 1
        entry["ok"] = True
        if "check" not in flags:
            world["tables"] = staged["tables"]
            world["handle"] = staged.get("handle", world["handle"])
        return "", "", 0


# ── сторона теста ────────────────────────────────────────────────────────────
class Nft:
    """Подставное ядро nftables над подставной системой (ставит программу `nft`)."""

    def __init__(self, system: Any, *, install: bool = True) -> None:
        self.system = system
        self.state = {"state": str(system.state), "root": str(system.root)}
        with _locked(self.state):
            pass
        if install:
            system.program("nft", handler=HANDLER, state=self.state)

    @contextlib.contextmanager
    def world(self) -> Iterator[dict[str, Any]]:
        with _locked(self.state) as w:
            yield w

    def _get(self) -> dict[str, Any]:
        with _locked(self.state) as w:
            return json.loads(json.dumps(w))

    # руки снаружи
    def load(self, text: str) -> None:
        """Поставить текст в ядро мимо службы хоста (администратор, генератор обвязки)."""
        with _locked(self.state) as w:
            staged = S.run(w, text)
            w["tables"], w["handle"] = staged["tables"], staged.get("handle", w["handle"])

    def drop_table(self, key: str) -> None:
        with _locked(self.state) as w:
            w["tables"].pop(key, None)

    def reboot(self) -> None:
        """Перезагрузка без файла загрузки: в ядре ничего нет."""
        with _locked(self.state) as w:
            w["tables"] = {}

    def edit_set(self, key: str, name: str, elems: Sequence[str]) -> None:
        with _locked(self.state) as w:
            w["tables"][key]["sets"][name]["elems"] = list(elems)

    def count(self, key: str, name: str, elem: str, packets: int) -> None:
        """Динамический набор насчитал `packets` на элементе (элемент добавляется, если его нет)."""
        with _locked(self.state) as w:
            s = w["tables"][key]["sets"][name]
            if elem not in s["elems"]:
                s["elems"].append(elem)
            s.setdefault("counted", {})[elem] = packets

    def counter_add(self, key: str, name: str, add: int) -> None:
        with _locked(self.state) as w:
            w["tables"][key]["counters"][name] += add

    def set_rule_counter(self, key: str, chain: str, needle: str, packets: int) -> None:
        """Правило цепочки, содержащее `needle`, насчитало `packets` (счётчик `counter`)."""
        with _locked(self.state) as w:
            rules = w["tables"][key]["chains"][chain]["rules"]
            for i, r in enumerate(rules):
                if needle in r:
                    head, sep, _tail = r.partition("counter")
                    tail = _tail
                    if tail.strip().startswith("packets"):
                        tail = " " + " ".join(tail.split()[4:])
                    rules[i] = f"{head}counter packets {packets} bytes {packets * 100}{tail}" if sep else r
                    return
            raise AssertionError(f"в цепочке {key} {chain} нет правила с {needle!r}: {rules}")

    def fail(self, when: str = "load", *, match: str = "", code: int = 1,
             err: str = "Error: Could not process rule: Operation not permitted\n", times: int | None = None) -> None:
        """Ядро отказывает: `when` — `check` (`-c`), `load` (постановка), `list` (чтение) или `any`."""
        with _locked(self.state) as w:
            w["fail"].insert(0, {"when": when, "match": match, "code": code, "err": err, "times": times})

    def heal(self) -> None:
        with _locked(self.state) as w:
            w["fail"] = []

    # что видно тесту
    def tables(self) -> list[str]:
        return list(self._get()["tables"])

    def table(self, key: str) -> dict[str, Any] | None:
        found: dict[str, Any] | None = self._get()["tables"].get(key)
        return found

    def chain(self, key: str, name: str) -> dict[str, Any] | None:
        t = self.table(key)
        return None if t is None else t["chains"].get(name)

    def rules(self, key: str, name: str) -> list[str]:
        c = self.chain(key, name)
        return [] if c is None else list(c["rules"])

    def set_elems(self, key: str, name: str) -> list[str] | None:
        t = self.table(key)
        if t is None or name not in t["sets"]:
            return None
        return list(t["sets"][name]["elems"])

    def loads(self, *, check: bool | None = None, ok: bool | None = None) -> list[dict[str, Any]]:
        return [e for e in self._get()["loads"] if (check is None or e["check"] == check)
                and (ok is None or e["ok"] == ok)]

    def commands(self) -> list[dict[str, Any]]:
        return list(self._get()["commands"])

    def changes(self) -> int:
        """Сколько раз ядро меняли (принятые постановки и команды, без проверок)."""
        w = self._get()
        return sum(1 for e in w["loads"] if e["ok"] and not e["check"]) + \
            sum(1 for e in w["commands"] if e["ok"] and not e["check"])

    def find_set(self, elem: str) -> tuple[str, str]:
        """Таблица и набор, где стоит элемент `elem` (единственные)."""
        found = [(k, n) for k, t in self._get()["tables"].items() for n, s in t["sets"].items() if elem in s["elems"]]
        assert len(found) == 1, f"элемент {elem} в ядре не ровно в одном наборе: {found}"
        return found[0]


__all__ = ["Nft", "HANDLER", "handle", "WORLD"]
