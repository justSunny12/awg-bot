"""Подставной `systemctl` для тестов зоны — обработчик правила подставной программы.

Только стандартная библиотека: модуль грузит процесс подставной программы. Картина — данные
правила (`state`): `guest` — юнит гостевого экземпляра (`active`, `activating`, `inactive`,
`failed`, `silent` — ответ без слов, `down` — systemd не отвечает), `open` — юнит процесса
открытия (`none` — его нет, `running`, `exited` с `result` и `status`, `down`), `verbs` — код
ответа на глагол (`start`, `stop`, …), по умолчанию 0.
"""
from __future__ import annotations

from typing import Any, Sequence

BUS_DOWN = "Failed to connect to bus: No such file or directory\n"


def _which(args: Sequence[str]) -> str:
    joined = " ".join(args)
    if "rsvopen" in joined:
        return "open"
    if "guest" in joined:
        return "guest"
    return "other"


def _show_guest(state: str) -> str:
    sub = {"active": "running", "activating": "start", "inactive": "dead", "failed": "failed"}.get(state, "dead")
    return (f"LoadState=loaded\nActiveState={state}\nSubState={sub}\nResult=success\nExecMainStatus=0\n"
            f"MemoryMax=infinity\n")


def _show_open(open_: dict[str, Any]) -> str:
    run = open_.get("run", "none")
    if run == "none":
        return "LoadState=not-found\nActiveState=inactive\nSubState=dead\nResult=success\nExecMainStatus=0\n"
    if run == "running":
        return "LoadState=loaded\nActiveState=active\nSubState=running\nResult=success\nExecMainStatus=0\n"
    result = open_.get("result", "success")
    status = open_.get("status", 0)
    active = "inactive" if result == "success" else "failed"
    sub = "dead" if result == "success" else "failed"
    return (f"LoadState=loaded\nActiveState={active}\nSubState={sub}\nResult={result}\n"
            f"ExecMainStatus={status}\nExecMainCode=1\n")


def systemctl(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    words = [a for a in args if not a.startswith("-")]
    verb = words[0] if words else ""
    which = _which(args)
    guest = state.get("guest", "inactive")
    open_ = state.get("open", {"run": "none"})
    if (which == "guest" and guest == "down") or (which == "open" and open_.get("run") == "down"):
        return "", BUS_DOWN, 1
    if verb == "is-active":
        if which == "guest":
            if guest == "silent":
                return "", "", 0
            return ("" if "--quiet" in args else guest + "\n"), "", 0 if guest in ("active", "activating") else 3
        if which == "open":
            run = open_.get("run", "none")
            return ("active\n" if run == "running" else "inactive\n"), "", 0 if run == "running" else 3
        return "inactive\n", "", 3
    if verb == "show":
        if which == "open":
            return _show_open(open_), "", 0
        if which == "guest":
            return _show_guest("active" if guest == "silent" else guest), "", 0
        return "LoadState=not-found\nActiveState=inactive\n", "", 0
    code = int(state.get("verbs", {}).get(verb, 0))
    return "", ("" if code == 0 else f"Job for unit {verb} failed\n"), code
