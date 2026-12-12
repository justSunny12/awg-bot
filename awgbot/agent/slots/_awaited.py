"""_awaited.py — уведомления, ждущие на самом шлюзе (`attn` снимка): шлюз шлёт поле, пока своего канала у него нет
(администратор ещё не открыл диалог с ботом шлюза или бот не работает). Стало больше нуля — одно событие с числом,
вернулось к нулю или поля нет — ждущее снято. Нить события на слот считает очередь по записи каталога; здесь она
нужна только для снятия ждущего. Вопросы шлюза человеку задаёт бот шлюза — сервер о них событием не говорит.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.kernel.events import Emitter
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto import events as ev
from awgbot.proto import events_load

ATTN_MAX: Final = 999


def attn(snap: Snapshot | None) -> int:
    """Сколько уведомлений ждёт в очереди шлюза по снимку; поля нет, оно вне предела — ноль: «не узнать» — не
    повод говорить."""
    got = snap.attn if snap is not None else None
    return got if isinstance(got, int) and 0 < got <= ATTN_MAX else 0


def thread(kind: str, variant: str, slot: int) -> str | None:
    tpl = events_load.catalog()[kind].resolved(variant).thread
    return None if tpl is None else tpl.key({"slot": {"id": int(slot)}}, variant)


def withdraw_unread(events: Emitter, slot: int) -> None:
    t = thread(ev.evt_gateway_notices_unread, "", slot)
    if t:
        events.withdraw(t)


def say_unread(events: Emitter, slot: Mapping[str, object], count: int) -> None:
    events.emit(ev.evt_gateway_notices_unread, "", {"slot": dict(slot), "count": int(count)})


__all__ = ["ATTN_MAX", "attn", "say_unread", "thread", "withdraw_unread"]
