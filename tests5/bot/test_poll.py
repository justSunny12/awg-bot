"""Опрос Telegram (`bot/tg/poll.py`) на подставном диспетчере и подставной сессии Bot API: опрос, кончившийся
без остановки, поднимается снова с растущим отступом, а после ответа Telegram на опрос отступ снова первый;
`deleteWebhook` без сброса очереди — до опроса, пока не пройдёт один раз, отказ опрос не останавливает;
остановка не начатого опроса снимает его задачу.

Цена ошибки: накопленный отступ после долгой работы — бот глух минутами после редкого сбоя; вебхук, оставшийся
на токене, — `getUpdates` отвечает отказом бесконечно; не снятая задача держит остановку процесса.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

from aiogram import Bot

from awgbot.bot.tg.poll import Poller
from tests5.bot._agent import until
from tests5.kit.tg import Tg, net, ok

Run = Callable[[Bot], Awaitable[None]]


class Dp:
    """Подставной диспетчер: каждый подъём опроса — следующий сценарий из `runs` (последний остаётся)."""

    def __init__(self, *runs: Run) -> None:
        self.runs = list(runs)
        self.started = 0
        self.update = SimpleNamespace(outer_middleware=lambda fn: None)

    def resolve_used_update_types(self) -> list[str]:
        return ["message"]

    async def start_polling(self, bot: Bot, **kw: Any) -> None:
        self.started += 1
        run = self.runs.pop(0) if len(self.runs) > 1 else self.runs[0]
        await run(bot)

    async def stop_polling(self) -> None:
        raise RuntimeError("Polling is not started")


async def _fails(bot: Bot) -> None:
    raise RuntimeError("no network at start")


async def _answers_then_fails(bot: Bot) -> None:
    await bot.get_updates()
    raise RuntimeError("broken later")


class Pauses:
    """Ожидание отступа: записывает его и отпускает сразу; после `upto` записей — держит."""

    def __init__(self, upto: int) -> None:
        self.seen: list[float] = []
        self._upto = upto

    async def __call__(self, delay: float) -> None:
        self.seen.append(delay)
        if len(self.seen) >= self._upto:
            await asyncio.Event().wait()


def _bot(tg: Tg) -> Bot:
    return Bot("4242:" + "DUMMY" * 5, session=tg)


def _poller(dp: Dp, tg: Tg, pause: tuple[float, float], pauses: Pauses) -> Poller:
    fake: Any = dp
    return Poller(fake, _bot(tg), pause=pause, sleep=pauses)


async def test_the_restart_pause_grows_and_starts_over_after_an_answered_poll():
    tg = Tg().on("deleteWebhook", ok(True)).on("getUpdates", ok([]))
    dp = Dp(_fails, _fails, _answers_then_fails, _fails)
    pauses = Pauses(upto=4)
    poller = _poller(dp, tg, (1.0, 8.0), pauses)
    poller.start()
    await until(lambda: len(pauses.seen) == 4)
    first, second, after_answer, next_one = pauses.seen
    assert 0.6 <= first <= 1.4 and 1.2 <= second <= 2.8, "отступ растёт"
    assert 0.6 <= after_answer <= 1.4, "после ответа на опрос — снова первый"
    assert 1.2 <= next_one <= 2.8
    await poller.stop()
    assert dp.started == 4


async def test_the_webhook_is_removed_until_it_goes_through_once_and_polling_goes_anyway():
    tg = Tg().on("deleteWebhook", net(connect=True), ok(True)).on("getUpdates", ok([]))
    dp = Dp(_fails)
    pauses = Pauses(upto=3)
    poller = _poller(dp, tg, (0.01, 0.02), pauses)
    poller.start()
    await until(lambda: len(pauses.seen) == 3)
    assert dp.started == 3, "отказ deleteWebhook опрос не останавливает"
    hooks = [m for m in tg.sent if m.__api_method__ == "deleteWebhook"]
    assert len(hooks) == 2 and all(m.drop_pending_updates is False for m in hooks)
    await poller.stop()


async def test_a_stop_before_polling_started_takes_the_task_off():
    tg = Tg().on("deleteWebhook", ok(True))
    pauses = Pauses(upto=1)
    poller = _poller(Dp(_fails), tg, (0.01, 0.02), pauses)
    poller.start()
    await until(lambda: len(pauses.seen) == 1)
    await asyncio.wait_for(poller.stop(), 5)
    assert await poller.settle(1.0) is True
