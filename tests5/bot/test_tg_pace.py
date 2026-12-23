"""Единый темп запросов бота (`bot/tg/pace.py`) и пауза цикла доставки (`Backoff`).

Цена ошибки: темп на каждое место окна — в шесть раз больше дозволенного Telegram (так было до 4.2.0); свой темп
у каждого потребителя — вдвое; темп чата, держащий весь бот, — уведомления ползут по секунде на адресата; память
чатов без уборки растёт с каждым адресатом; отступ сети без роста или без сброса — маячок или вечная пауза.
Время — подставными часами: сон темпа ставит ждущего в очередь пробуждений, часы двигает тест.
"""
from __future__ import annotations

import asyncio
import gc
import heapq
from typing import Any

import pytest
from aiogram import Bot

from awgbot.bot.place import Place
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg.pace import NET_HIGH_S, NET_LOW_S, Backoff, Pace, of
from awgbot.bot.tg.send import Sent, send
from tests5.kit.tg import Tg, ok, retry

TOKEN = "4242:" + "DUMMY" * 5
STEP = 1 / 20
EPS = 1e-9


class VClock:
    """Подставные часы: `sleep` ждёт своего момента, `run` будит ждущих по порядку моментов, когда все
    остальные задачи встали."""

    def __init__(self) -> None:
        self.now = 0.0
        self._wake: list[tuple[float, int, asyncio.Future[None]]] = []
        self._n = 0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._n += 1
        heapq.heappush(self._wake, (self.now + max(0.0, seconds), self._n, fut))
        await fut

    async def run(self, aw: Any) -> Any:
        task = asyncio.ensure_future(aw)
        while not task.done():
            for _ in range(30):                                  # дать встать всем, кого разбудили
                await asyncio.sleep(0)
            if task.done():
                break
            assert self._wake, "задачи стоят, а будить некого"
            at, _, fut = heapq.heappop(self._wake)
            self.now = max(self.now, at)
            fut.set_result(None)
        return task.result()


def _pace(clk: VClock) -> Pace:
    return Pace(clock=clk, sleep=clk.sleep)


def _per_second(starts: list[float]) -> int:
    starts = sorted(starts)
    return max(sum(1 for s in starts if t <= s < t + 1.0 - EPS) for t in starts)


def _gaps_ok(starts: list[float], step: float) -> bool:
    starts = sorted(starts)
    return all(b - a >= step - EPS for a, b in zip(starts, starts[1:]))


async def test_the_window_holds_at_most_six_at_once_and_returns_every_result():
    clk = VClock()
    pace = _pace(clk)
    live = peak = 0

    async def fn(chat: int) -> int:
        nonlocal live, peak
        await pace.turn(chat)
        live += 1
        peak = max(peak, live)
        await clk.sleep(0.5)
        live -= 1
        return chat

    out = await clk.run(pace.window(range(20), fn))
    assert peak == 6 and out == list(range(20))


async def test_an_error_of_one_does_not_break_the_others():
    clk = VClock()
    pace = _pace(clk)

    async def fn(chat: int) -> int:
        await pace.turn(chat)
        if chat == 2:
            raise RuntimeError("DUMMY")
        return chat

    out = await clk.run(pace.window(range(5), fn))
    assert [o for o in out if not isinstance(o, BaseException)] == [0, 1, 3, 4]
    assert isinstance(out[2], RuntimeError)


async def test_starts_of_the_whole_window_are_at_most_twenty_a_second():
    """Не окно × темп: шесть мест окна делят одни 20 стартов в секунду."""
    clk = VClock()
    pace = _pace(clk)
    starts: list[float] = []

    async def fn(chat: int) -> None:
        await pace.turn(chat)
        starts.append(clk.now)

    await clk.run(pace.window(range(60), fn))
    assert len(starts) == 60 and _per_second(starts) <= 20 and _gaps_ok(starts, STEP)
    assert max(starts) == pytest.approx(59 * STEP)


async def test_one_chat_starts_once_a_second_in_turn():
    clk = VClock()
    pace = _pace(clk)
    starts: list[float] = []

    async def one() -> None:
        await pace.turn(7)
        starts.append(clk.now)

    await clk.run(asyncio.gather(*(one() for _ in range(5))))
    assert sorted(starts) == pytest.approx([0.0, 1.0, 2.0, 3.0, 4.0])


async def test_two_chats_do_not_wait_for_each_other_beyond_the_bot_step():
    clk = VClock()
    pace = _pace(clk)
    starts: dict[int, list[float]] = {1: [], 2: []}

    async def one(chat: int) -> None:
        await pace.turn(chat)
        starts[chat].append(clk.now)

    await clk.run(asyncio.gather(*(one(c) for _ in range(3) for c in (1, 2))))
    assert sorted(starts[1]) == pytest.approx([0.0, 1.0, 2.0])
    assert sorted(starts[2]) == pytest.approx([STEP, 1.0 + STEP, 2.0 + STEP])


async def test_the_bot_slot_is_the_nearest_free_gap_not_after_the_last_booking():
    """Чат 1 забронировал три секунды подряд: чат 2 встаёт в промежуток после первой брони, а не после третьей."""
    clk = VClock()
    pace = _pace(clk)
    starts: dict[int, list[float]] = {1: [], 2: []}

    async def one(chat: int) -> None:
        await pace.turn(chat)
        starts[chat].append(clk.now)

    await clk.run(asyncio.gather(*(one(c) for c in (1, 1, 1, 2, 2, 2))))
    assert sorted(starts[1]) == pytest.approx([0.0, 1.0, 2.0])
    assert min(starts[2]) == pytest.approx(STEP)


async def test_two_consumers_on_one_pace_stay_within_twenty_a_second_together():
    clk = VClock()
    pace = _pace(clk)
    starts: list[float] = []

    async def fn(chat: int) -> None:
        await pace.turn(chat)
        starts.append(clk.now)

    delivery = pace.window(range(0, 30), fn)
    edits = pace.window(range(100, 130), fn)
    await clk.run(asyncio.gather(delivery, edits))
    assert len(starts) == 60 and _per_second(starts) <= 20 and _gaps_ok(starts, STEP)


async def test_one_pace_per_bot_object():
    a, b = Bot(TOKEN, session=Tg()), Bot(TOKEN, session=Tg())
    assert of(a) is of(a) and of(a) is not of(b), "по объекту, не по токену"
    key = id(b)
    del b
    gc.collect()
    assert key not in tg_pace._paces


async def test_a_too_many_requests_amid_a_batch_keeps_the_window_and_delivers_all():
    clk = VClock()
    pace = _pace(clk)
    msg = {"message_id": 1, "date": 0, "chat": {"id": 1, "type": "private"}, "text": "x"}
    tg = Tg().on("sendMessage", ok(msg), ok(msg), retry(2), ok(msg))
    bot = Bot(TOKEN, session=tg)
    out = await clk.run(pace.window(range(10), lambda c: send(bot, Place(c), "x", None, silent=False, pace=pace)))
    assert all(isinstance(s, Sent) and s.done for s in out) and len(out) == 10
    assert tg.names() == ["sendMessage"] * 11


async def test_chat_memory_does_not_grow_after_silence():
    clk = VClock()
    pace = _pace(clk)

    async def fn(chat: int) -> None:
        await pace.turn(chat)

    await clk.run(pace.window(range(200), fn))
    assert pace.chats() <= 21, "помнит только чаты, стартовавшие за последнюю секунду"
    clk.now += 1.0
    assert pace.chats() == 0
    await clk.run(fn(5))
    assert pace.chats() == 1


def test_network_backoff_grows_to_sixty_and_success_resets_it():
    back = Backoff(rnd=lambda: 0.5)                              # середина разброса внутри границ шага
    net = Sent("network")
    # база 5 → [5, 7]; 10 → [6, 14]; 20 → [12, 28]; 40 → [24, 56]; 60 → [36, 60]
    assert [back.after(net) for _ in range(6)] == pytest.approx([6.0, 10.0, 20.0, 40.0, 48.0, 48.0])
    assert back.after(Sent("ok", message=1)) == 0.0
    assert back.after(net) == pytest.approx(6.0)
    back.after(net)
    assert back.after(Sent("same")) == 0.0 and back.after(net) == pytest.approx(6.0)


@pytest.mark.parametrize("edge", [0.0, 0.999999])
def test_network_backoff_is_jittered_within_bounds(edge):
    back = Backoff(rnd=lambda: edge)
    pauses = [back.after(Sent("network")) for _ in range(8)]
    assert all(NET_LOW_S <= p <= NET_HIGH_S for p in pauses)
    assert pauses[1] != 10.0, "со сдвигом, не строго периодически"


def test_later_waits_what_telegram_said_and_keeps_the_growth():
    back = Backoff(rnd=lambda: 0.5)
    back.after(Sent("network"))
    assert back.after(Sent("later", retry_after=120)) == 120.0
    assert back.after(Sent("network")) == pytest.approx(10.0), "пауза 429 — про темп, не про связь"


@pytest.mark.parametrize("outcome", ["other", "markup", "gone"])
def test_any_answer_of_telegram_resets_the_growth_without_a_pause(outcome):
    back = Backoff(rnd=lambda: 0.5)
    back.after(Sent("network"))
    back.after(Sent("network"))
    assert back.after(Sent(outcome)) == 0.0                      # type: ignore[arg-type]
    assert back.after(Sent("network")) == pytest.approx(6.0), "Telegram ответил — канал жив"


def test_the_spread_does_not_stick_to_the_edges():
    low = Backoff(rnd=lambda: 0.1)
    assert NET_LOW_S < low.after(Sent("network")), "первая пауза не прилипает к нижней границе"
    high = Backoff(rnd=lambda: 0.9)
    pauses = [high.after(Sent("network")) for _ in range(8)]
    assert pauses[-1] < NET_HIGH_S, "долгая пауза не прилипает к верхней границе"
    assert all(NET_LOW_S <= p <= NET_HIGH_S for p in pauses)


def test_without_a_source_the_spread_stays_within_bounds():
    back = Backoff()
    pauses = [back.after(Sent("network")) for _ in range(20)]
    assert all(NET_LOW_S <= p <= NET_HIGH_S for p in pauses) and pauses[0] <= NET_LOW_S * 1.4
