"""poll.py — длинный опрос Telegram: подъём, снятие вебхука, остановка с начатыми обработчиками.

Опрос — `dp.start_polling(polling_timeout=50, allowed_updates=…)` своей задачей. Опрос, кончившийся без
остановки (сеть на старте опроса, сбой), поднимается снова с отступом: бот без опроса глух, а у юнита нет
причины его перезапускать. Отступ растёт от первого до последнего и сбрасывается, если с прошлого подъёма
Telegram хоть раз ответил на опрос: редкий сбой после долгой работы не ждёт накопленного отступа.

До опроса — `deleteWebhook` без сброса очереди, пока он не пройдёт один раз: хост мог прийти с вебхуком на
этом токене (пара серверов прежних выпусков держала право отвечать вебхуком), а с вебхуком `getUpdates`
отвечает отказом бесконечно. Отказ — строка журнала, опрос всё равно.

Остановка: `stop_polling` (опрос не начат — задача снимается), затем начатые обработчики обновлений
доходят до конца с пределом — нажатие, ответ на которое уже ушёл агенту, не обрывается на полпути;
не дошедшие за предел снимаются.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Final

from aiogram.methods import GetUpdates

from awgbot.common import backoff

if TYPE_CHECKING:
    from aiogram import Bot, Dispatcher

log = logging.getLogger("awgbot.bot.tg")

POLL_S: Final = 50                        # длинный опрос getUpdates: столько Telegram держит пустой ответ

Sleep = Callable[[float], Awaitable[None]]


class Poller:
    """Опрос диспетчера `dp` ботом `bot`; `pause` — отступ подъёма (первый, последний), `sleep` — его ожидание."""

    def __init__(self, dp: Dispatcher, bot: Bot, *, pause: tuple[float, float], sleep: Sleep = asyncio.sleep) -> None:
        self._dp: Final = dp
        self._bot: Final = bot
        self._first, self._last = pause
        self._sleep: Final = sleep
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._answered = False                                   # Telegram ответил на опрос с прошлого подъёма
        self._unhooked = False
        self._handlers: set[asyncio.Task[Any]] = set()
        bot.session.middleware(self._seen)
        # снаружи всех посредников диспетчера: начатым считается и обновление, которое вход ещё судит
        dp.update.outer_middleware(self._track)

    @property
    def handlers(self) -> int:
        """Сколько обработчиков обновлений сейчас в работе."""
        return len(self._handlers)

    def start(self) -> None:
        self._task = asyncio.ensure_future(self._run())

    async def _seen(self, make_request: Any, bot: Bot, method: Any) -> Any:
        result = await make_request(bot, method)
        if isinstance(method, GetUpdates):
            self._answered = True
        return result

    async def _track(self, handler: Callable[[Any, dict[str, Any]], Awaitable[Any]], event: Any,
                     data: dict[str, Any]) -> Any:
        me = asyncio.current_task()
        if me is not None:
            self._handlers.add(me)
        try:
            return await handler(event, data)
        finally:
            if me is not None:
                self._handlers.discard(me)

    async def _unhook(self) -> None:
        if self._unhooked:
            return
        try:
            await self._bot.delete_webhook(drop_pending_updates=False)
        except Exception as e:                                   # noqa: BLE001 — опрос важнее
            log.warning("вебхук токена не снят (deleteWebhook: %s) — опрашиваю всё равно", type(e).__name__)
            return
        self._unhooked = True

    async def _run(self) -> None:
        delay = self._first
        while not self._stopping:
            await self._unhook()
            self._answered = False
            try:
                await self._dp.start_polling(self._bot, polling_timeout=POLL_S,
                                             allowed_updates=self._dp.resolve_used_update_types(),
                                             handle_signals=False, close_bot_session=False)
                if self._stopping:
                    return
                log.warning("опрос Telegram кончился без остановки — поднимаю снова")
            except Exception as e:                               # noqa: BLE001 — бот без опроса глух
                log.warning("опрос Telegram остановился (%s) — поднимаю снова", type(e).__name__)
            if self._answered:
                delay = self._first
            await self._sleep(backoff.jitter(delay))
            delay = min(self._last, delay * 2)

    async def stop(self) -> None:
        """Остановить опрос: начатый — `stop_polling` (текущий `getUpdates` снимается), не начатый (отступ,
        снятие вебхука) — снять задачу."""
        task = self._task
        if task is None:
            return
        self._stopping = True
        try:
            await self._dp.stop_polling()
        except RuntimeError:                                     # опрос не начат: останавливать нечего
            pass
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def settle(self, limit: float) -> bool:
        """Дождаться начатых обработчиков не дольше `limit`; не дошедшие снять. `True` — дошли все."""
        running = set(self._handlers)
        if not running:
            return True
        _, late = await asyncio.wait(running, timeout=limit)
        for task in late:
            task.cancel()
        await asyncio.gather(*late, return_exceptions=True)
        if late:
            log.warning("остановка: обработчиков обновлений не дошло до конца за %s с — %d сняты", limit, len(late))
        return not late


__all__ = ["POLL_S", "Poller", "Sleep"]
