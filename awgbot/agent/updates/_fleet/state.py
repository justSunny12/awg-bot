"""state.py — ход набора и состояние шлюзов в нём: чтение и запись ключей модуля."""
from __future__ import annotations

from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet.common import Rec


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
        return c.host.busy()
    except HostRefused:
        return True


__all__ = ["busy", "gw", "gw_set", "release_set", "run", "run_set"]
