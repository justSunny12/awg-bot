"""state.py — ход набора и состояние шлюзов в нём: чтение и запись ключей модуля."""
from __future__ import annotations

import logging

from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet.common import Rec

log = logging.getLogger("awgbot.agent.updates")


def run(c: Ctx) -> Rec:
    return c.store.get_dict(st.RUN)


def run_set(c: Ctx, value: Rec) -> None:
    c.store.put_dict(st.RUN, value)


def gw(c: Ctx, slot: int) -> Rec:
    return c.store.gw(slot)


def gw_set(c: Ctx, slot: int, value: Rec) -> None:
    c.store.gw_put(slot, value)


def release_set(c: Ctx, tag: str) -> None:
    """Выпуск набора поверх версии сервера (выпуск только для шлюзов) — пишет только фиксация хода."""
    c.store.put(st.RELEASE, tag or "")


def busy(c: Ctx) -> bool:
    """Идёт установка (`update.state().busy`); не узнать — не «свободна»: такт новых команд не шлёт."""
    from awgbot.agent.kernel.host import HostRefused
    try:
        return bool(c.host.state().busy)
    except HostRefused:
        return True


def free(c: Ctx) -> str | None:
    """Можно ли начать ступень: `None` — установщик свободен и заданий службы хоста нет; `busy` — занято;
    `host` — не прочитано (не узнать — не «свободно»)."""
    from awgbot.agent.kernel.host import HostRefused
    try:
        got = c.host.state()
    except HostRefused as e:
        log.info("набор: занятость службы хоста не прочитана: %s", e)
        return "host"
    return "busy" if got.busy or got.jobs else None


__all__ = ["busy", "free", "gw", "gw_set", "release_set", "run", "run_set"]
