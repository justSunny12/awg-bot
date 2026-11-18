"""Подставные `systemctl` и `ip` для тестов зоны — обработчики правил подставных программ.

Только стандартная библиотека: модуль грузит процесс подставной программы.

`systemctl`: картина — данные правила (`state`): `guest` — юнит гостевого экземпляра (`active`,
`activating`, `inactive`, `failed`, `silent` — ответ без слов, `down` — systemd не отвечает),
`open` — юнит процесса открытия (`none` — его нет, `running`, `exited` с `result` и `status`,
`down`), `verbs` — код ответа на глагол (`start`, `stop`, …), по умолчанию 0.

`ip` зондов кворума: интерфейсы — в файле картины (`state["world"]`), пространства — файлами
`/run/netns/<имя>` подставного корня (`state["root"]`), как их видит служба хоста;
`ip netns exec <пространство> <программа> …` запускает названную подставную программу (её
вызов виден в журнале под её именем), имена интерфейсов у хоста и в пространстве не
пересекаются — картина одна на оба.
"""
from __future__ import annotations

import json
import os
import subprocess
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


def _world(state: Any) -> dict[str, Any]:
    try:
        with open(state["world"], encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    got.setdefault("links", {})
    return got


def _keep(state: Any, world: dict[str, Any]) -> None:
    with open(state["world"], "w", encoding="utf-8") as f:
        json.dump(world, f)


def _no_dev(name: str) -> tuple[str, str, int]:
    return "", f'Device "{name}" does not exist.\n', 1


def ip(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    words = list(args)
    if words[:2] == ["netns", "exec"] and len(words) > 3:
        done = subprocess.run(words[3:], input=stdin, capture_output=True, env=dict(os.environ), check=False)
        return done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace"), done.returncode
    ns_dir = os.path.join(state["root"], "run", "netns")
    if words[:2] == ["netns", "add"] and len(words) == 3:
        os.makedirs(ns_dir, exist_ok=True)
        open(os.path.join(ns_dir, words[2]), "w").close()
        return "", "", 0
    if words[:2] == ["netns", "del"] and len(words) == 3:
        try:
            os.unlink(os.path.join(ns_dir, words[2]))
        except FileNotFoundError:
            return "", f'Cannot remove namespace file "{words[2]}": No such file or directory\n', 1
        return "", "", 0
    world = _world(state)
    links: dict[str, Any] = world["links"]
    if words[:2] == ["-o", "link"] and words[2:3] == ["show"]:
        return "".join(f"{i + 2}: {n}: <POINTOPOINT,NOARP,UP> mtu 1420\n" for i, n in enumerate(links)), "", 0
    if words[:1] == ["link"] and len(words) >= 3:
        verb, name = words[1], words[2]
        if verb == "add":
            links[name] = {}
            _keep(state, world)
            return "", "", 0
        if name not in links:
            return _no_dev(name)
        if verb == "del":
            links.pop(name)
            _keep(state, world)
        elif verb == "set" and words[3:4] == ["name"] and len(words) == 5:
            links[words[4]] = links.pop(name)
            _keep(state, world)
        return "", "", 0
    if words[:1] in (["addr"], ["route"]) and "dev" in words:
        name = words[words.index("dev") + 1] if words.index("dev") + 1 < len(words) else ""
        return ("", "", 0) if name in links else _no_dev(name)
    return "", "", 0
