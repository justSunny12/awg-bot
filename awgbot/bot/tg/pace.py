"""pace.py — единый темп запросов бота к Telegram: один на процесс, на бота не больше `BOT_RATE` стартов в
секунду, в одном чате не чаще раза в `CHAT_S`, параллельно — окно `WINDOW`.

Потребителей двое, и темп у них общий: доставка событий агента (`tg/send.py` и цикл очереди событий) и правка
записей сообщений (`lists/msgs`). Telegram считает предел по боту и по чату, а не по тому, кто в процессе шлёт:
два своих темпа вместе дали бы вдвое больше дозволенного. Поэтому экземпляр на бота один — `of(bot)`; тесты
передают свой `Pace` с подставными часами и сном.

Место в темпе бота и в темпе чата бронируется в момент вызова `turn`, сон — после брони: разом ждущие не
стартуют вместе, а встают в очередь с шагом. Бронь бота — ближайшее окно в общей сетке стартов, а не «после
последней брони»: чат, которому ждать свою секунду, не держит другие чаты сверх темпа бота.

Чего здесь нет: замка чата (у правки записей — свой, перечитать запись под замком), правил ответа 429 (их
держит вызывающий: у доставки — `send.py`, у правки записей — свои сроки) и темпа обработчиков экранов (они его
не берут: на нажатие человека отвечают сразу; кроме сообщения, которое нельзя потерять, — `send.persist`). `Backoff` — пауза цикла доставки после сбоя сети или 429.
"""
from __future__ import annotations

import asyncio
import bisect
import random
import time
import weakref
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Any, Final, TypeVar

if TYPE_CHECKING:
    from aiogram import Bot

    from .send import Sent

T = TypeVar("T")
I = TypeVar("I")

BOT_RATE: Final = 20            # стартов в секунду на бота
CHAT_S: Final = 1.0             # в одном чате — не чаще раза в столько секунд
WINDOW: Final = 6               # чатов разом

NET_LOW_S: Final = 5.0          # отступ цикла доставки после сбоя сети: первый
NET_HIGH_S: Final = 60.0        # и наибольший
NET_SPREAD: Final = 0.4         # разброс отступа: доля базы шага в обе стороны


class Pace:
    """Темп запросов одного бота: общий шаг стартов и шаг в каждом чате."""

    def __init__(self, *, bot_rate: float = BOT_RATE, chat_s: float = CHAT_S,
                 clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], Awaitable[Any]] | None = None) -> None:
        self.step = 1.0 / float(bot_rate)
        self.chat_s = float(chat_s)
        self.clock = clock or time.monotonic
        # сон темпа — он же сон вызывающих, которым надо ждать на месте (пауза 429): одни часы на процесс
        self.sleep = sleep or asyncio.sleep
        self._starts: list[float] = []          # брони стартов бота по возрастанию: прошедшие снимаются
        self._chats: dict[int, float] = {}      # чат → его последний (или забронированный) старт

    def _forget(self, now: float) -> None:
        # старт бота старше шага больше ни с кем не спорит; чат, молчащий дольше своего шага, — тоже
        cut = bisect.bisect_right(self._starts, now - self.step)
        del self._starts[:cut]
        for chat in [c for c, at in self._chats.items() if at <= now - self.chat_s]:
            del self._chats[chat]

    def _slot(self, at: float) -> float:
        # ближайший момент не раньше `at`, отстоящий от каждой брони не меньше чем на шаг
        for start in self._starts:
            if start <= at - self.step:
                continue
            if start >= at + self.step:
                break
            at = start + self.step
        return at

    async def turn(self, chat: int) -> None:
        """Дождаться своего старта в чате `chat`: зовётся перед каждым запросом, в том числе повтором."""
        now = self.clock()
        self._forget(now)
        last = self._chats.get(chat)
        at = self._slot(max(now, last + self.chat_s if last is not None else now))
        bisect.insort(self._starts, at)
        self._chats[chat] = at
        if at > now:
            await self.sleep(at - now)

    async def window(self, items: Iterable[I], fn: Callable[[I], Awaitable[T]],
                     n: int = WINDOW) -> list[T | BaseException]:
        """`fn` по каждому элементу, разом не больше `n`; исключение одного не срывает остальных — оно в ответе
        на его месте. Темп чата `fn` берёт сам (`turn`): медленный адресат держит своё место окна, но не
        очередь остальных."""
        gate = asyncio.Semaphore(max(1, int(n)))

        async def one(item: I) -> T:
            async with gate:
                return await fn(item)
        return list(await asyncio.gather(*(one(i) for i in items), return_exceptions=True))

    def chats(self) -> int:
        """Сколько чатов темп сейчас помнит (только недавних)."""
        self._forget(self.clock())
        return len(self._chats)


_paces: dict[int, Pace] = {}


def of(bot: Bot) -> Pace:
    """Единственный темп этого объекта бота: оба потребителя берут его здесь, не договариваясь между собой.
    По объекту, а не по токену: у `Bot` равенство по токену, а темп живёт столько же, сколько объект."""
    key = id(bot)
    pace = _paces.get(key)
    if pace is None:
        pace = _paces[key] = Pace()
        weakref.finalize(bot, _paces.pop, key, None)
    return pace


class Backoff:
    """Пауза цикла доставки после исхода отправки: 429 — ждать, сколько сказал Telegram; сбой сети — отступ от
    `NET_LOW_S`, растущий вдвое до `NET_HIGH_S`, со сдвигом (строго периодический повтор выглядит маячком).

    Рост сбрасывает любой ответ Telegram, кроме паузы: удача, «без изменений» и отказы чату, файлу или разметке —
    канал жив, паузы нет. Пауза 429 рост не трогает: она про темп, а не про связь.

    Сдвиг берётся внутри границ, а не до зажима: зажатый разброс прилипал бы к краям — первая пауза к `NET_LOW_S`,
    долгая к `NET_HIGH_S` — и повтор снова становился бы строго периодическим."""

    def __init__(self, *, rnd: Callable[[], float] | None = None) -> None:
        self._rnd = rnd
        self._fails = 0

    def after(self, sent: Sent) -> float:
        """Сколько секунд ждать циклу перед следующим запросом после исхода `sent`."""
        if sent.outcome == "later":
            return float(sent.retry_after or 0)
        if sent.outcome != "network":
            self._fails = 0
            return 0.0
        base: float = min(NET_HIGH_S, NET_LOW_S * 2 ** min(self._fails, 8))
        self._fails += 1
        lo = max(NET_LOW_S, base * (1.0 - NET_SPREAD))
        hi = min(NET_HIGH_S, base * (1.0 + NET_SPREAD))
        if self._rnd is None:
            return random.uniform(lo, hi)
        return lo + (hi - lo) * self._rnd()


__all__ = ["BOT_RATE", "CHAT_S", "NET_HIGH_S", "NET_LOW_S", "WINDOW", "Backoff", "Pace", "of"]
