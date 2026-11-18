"""Исполнитель программ гостевой зоны для сборки службы хоста гостя (`core/guest.py`):
подставной `ZoneRunner` над теми же правилами и тем же журналом, что у `FakeSystem`.

Программы не запускаются: ответ берётся по правилам системы (`FakeSystem.program` с тем же
именем программы), запуск пишется в её журнал с `cwd = "zone"`. По договору `ZoneRunner`
программа вне перечня — `PermissionError`, не уложилась в срок (`hang`, ворота, задержка
больше срока) — `TimeoutError`, сразу и без сна.
"""
from __future__ import annotations

import base64
import os
from typing import Collection, Final, Sequence

from awgbot.core.guest import RunDone

from tests5.kit.core import rules
from tests5.kit.core.system import FakeSystem

# перечень программ исполнителя зоны (закрытый перечень агента — `reserve/guest/zonexec`)
ZONE_PROGRAMS: Final = frozenset({"awg", "ip", "nft", "iptables", "ping", "dnsmasq"})


class FakeZoneRunner:
    def __init__(self, system: FakeSystem, programs: Collection[str] = ZONE_PROGRAMS) -> None:
        self.system = system
        self.programs = frozenset(programs)
        self.timeouts: list[float] = []

    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None) -> RunDone:
        args = list(argv)
        if not args or os.path.basename(args[0]) not in self.programs:
            raise PermissionError(f"программа вне перечня зоны: {args[:1]}")
        prog = os.path.basename(args[0])
        state = str(self.system.state)
        index, ans = rules.answer(state, prog, args[1:])
        self.timeouts.append(timeout)
        rules.append(state, rules.JOURNAL, {
            "prog": prog, "argv": [prog, *args[1:]], "stdin": base64.b64encode(stdin or b"").decode("ascii"),
            "env": {}, "cwd": "zone", "pid": 0, "rule": index, "fds": []})
        if ans.get("hang") or (ans.get("gate") and not rules.gate_open(state, ans["gate"])) \
                or float(ans.get("delay", 0)) > timeout:
            raise TimeoutError(f"{prog}: не уложилась в {timeout} с")
        if ans.get("handler"):
            import importlib
            module, func = ans["handler"].split(":")
            out, err, code = getattr(importlib.import_module(module), func)(args[1:], stdin or b"", ans.get("state"))
        else:
            out, err, code = ans.get("out", ""), ans.get("err", ""), int(ans.get("code", 0))
        rules.append(state, rules.DONE, {"prog": prog, "pid": 0, "code": code})
        return RunDone(code, out.encode("utf-8"), err.encode("utf-8"))


__all__ = ["FakeZoneRunner", "ZONE_PROGRAMS"]
