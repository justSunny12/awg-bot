"""state.py — ход набора и состояние шлюзов в нём: чтение и запись ключей модуля."""
from __future__ import annotations

import logging
from typing import Protocol, Sequence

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


class Seen(Protocol):
    """Что такт берёт из ответа `update.state`: замок установки и идущие задания службы хоста."""
    @property
    def busy(self) -> bool: ...
    @property
    def jobs(self) -> Sequence[str]: ...


def read(c: Ctx) -> Seen | None:
    """Одно чтение занятости службы хоста; не прочитано — `None` (не узнать — не «свободно»)."""
    from awgbot.agent.kernel.host import HostRefused
    try:
        return c.host.state()
    except HostRefused as e:
        log.info("набор: занятость службы хоста не прочитана: %s", e)
        return None


def installing(got: Seen | None) -> bool:
    """Идёт установка; не прочитано — да: такт новых команд не шлёт."""
    return got is None or bool(got.busy)


def occupied(got: Seen | None) -> str | None:
    """Чем занято перед ступенью сервера: `None` — установщик свободен и заданий службы хоста нет; `busy` — занято;
    `host` — не прочитано."""
    if got is None:
        return "host"
    return "busy" if got.busy or got.jobs else None


def busy(c: Ctx) -> bool:
    """Идёт установка — своим чтением (шаг сервера в работе ждёт факта и вне такта)."""
    return installing(read(c))


__all__ = ["Seen", "busy", "gw", "gw_set", "installing", "occupied", "read", "release_set", "run", "run_set"]
