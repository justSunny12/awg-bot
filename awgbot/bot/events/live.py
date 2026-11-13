"""live.py — события, которые интерфейс показывает живым меню, а не словами шаблона.

Вопрос сервера на шлюзе с ботом — не уведомление, а экран с кнопками ответа: одно живое меню в
чате, первый вопрос очереди (ответ открывает следующий). Сборка шлюза называет таблицу «имя события →
корутина показа»; корутина отвечает, открыто ли меню. Исход для очереди:
- открыто — «доставлено»;
- показывать нечего (вопрос уже решён) — нить события снимается: доставкой это не назвать;
- Telegram не ответил по сети — «канал не ответил» (событие ждёт следующего такта); любой другой
  отказ — «не доставить», как у обычного события.

Сводка после простоя слов события не рисует, а живого меню не откроет: событие живого меню из неё
вынимается и идёт само (`unfold`), сводка говорит об остальных.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Final, Iterable, Mapping

from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter

from awgbot.proto import events_load
from awgbot.proto.eventq import DELIVERED, FAILED_NETWORK, FAILED_OTHER, Digest, Event

log = logging.getLogger("awgbot.events.telegram")

Show = Callable[[Event], Awaitable[bool]]
Live = Mapping[str, Show]
NOTHING: Final = ""                              # показывать нечего: нить снимается


def _network(e: BaseException) -> bool:
    """Отказ сети — то же правило, что у уведомителя; пауза флуд-контроля — тоже «ждать»."""
    return isinstance(e, (TelegramNetworkError, TelegramRetryAfter, asyncio.TimeoutError, OSError))


async def show(fn: Show, ev: Event) -> str:
    """Показать событие живым меню; ответ — исход для очереди или `NOTHING`."""
    try:
        opened = await fn(ev)
    except Exception as e:                       # noqa: BLE001 — отказ показа — исход события, не такта
        log.warning("%s: живое меню не открыто: %s", ev.name, e)
        return FAILED_NETWORK if _network(e) else FAILED_OTHER
    return DELIVERED if opened else NOTHING


def _group(ev: Event) -> str:
    return events_load.catalog()[ev.kind].resolved(ev.variant).digest


def unfold(digests: Iterable[Digest], waiting: Iterable[Event], live: Live) -> tuple[list[Digest], list[Event]]:
    """Сводки без событий живого меню и сами эти события (по порядку выпуска). Сводка, в которой
    других событий не осталось, не уходит."""
    rows = {e.seq: e for e in waiting if e.kind in live and not e.flaw}
    out: list[Digest] = []
    taken: list[Event] = []
    for d in digests:
        mine = [rows[s] for s in d.seqs if s in rows]
        if not mine:
            out.append(d)
            continue
        taken += mine
        groups = dict(d.groups)
        for e in mine:
            groups[_group(e)] = groups.get(_group(e), 0) - 1
        seqs = tuple(s for s in d.seqs if s not in rows)
        if seqs:
            out.append(Digest(d.to, {g: n for g, n in groups.items() if n > 0}, seqs,
                              max(0, d.mailed - sum(1 for e in mine if e.mailed))))
    return out, sorted(taken, key=lambda e: e.seq)
