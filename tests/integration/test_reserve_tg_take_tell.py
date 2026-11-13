"""Когда основа говорит человеку, что забрать канал Telegram не выходит: такты автомата и
исполнитель действий вместе, Telegram не отвечает на снятие вебхука.

Шаг возврата `take_tg` повторяет попытку каждым тактом и говорит один раз после сотой
попытки такта; вход в шаг, который сам выдал первую попытку (возврат без реплики, журнал),
её в счёт не берёт. Зависший вебхук и пульт повторяют без счёта и человеку об этом не
говорят. Новый эпизод возврата считает заново и говорит снова.

Цена ошибки: уведомление раньше — человек чинит Telegram, который вот-вот ответит;
позже или никогда — бот молчит у обеих сторон, а человек об этом не знает; второй раз в
том же эпизоде — шум, который учит не читать уведомления.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events as ev
from awgbot.runtime import rsvactions
from tests import eventkit
from tests.conftest import FakeBot

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


class _Tg:
    """Исполнитель канала: Telegram не снимает вебхук — каждая попытка в счёт."""

    def __init__(self):
        self.takes = 0
        self.ok = False

    def delete_webhook(self):
        self.takes += 1
        return self.ok

    def poll_start(self):
        return True

    def poll_stop(self):
        return True

    def webhook_info(self):
        return None

    def wake(self):
        pass


@pytest.fixture()
def tg(mv, monkeypatch):
    sent: list = []

    async def notify(bot, notes):
        sent.extend(notes)
    import awgbot.bot.notifier as notifier
    monkeypatch.setattr(notifier, "send_notifications", notify)
    fake = _Tg()
    rsvactions.setup(FakeBot(), mv.svc, tg=fake)
    fake.sent = sent
    fake.svc = mv.svc
    yield fake
    rsvactions._ctx.clear()


def _stuck(fake) -> list:
    """Сказанное «забрать не выходит» — событиями очереди; прежним путём его нет."""
    assert not eventkit.of(fake.sent, ev.evt_channel_take_stuck), "прежним путём"
    return eventkit.queued(fake.svc, ev.evt_channel_take_stuck)


async def _until_told(svc, fake, limit: int = 130) -> int:
    """Такты до первого уведомления; номер попытки, после которой оно пришло (0 — не пришло)."""
    for _ in range(limit):
        await rsvactions.run(svc.reserve_out_tick())
        if _stuck(fake):
            return fake.takes
    return 0


def _returning(svc, step: str) -> None:
    rm.go_away(svc)
    svc.reserve_set_out("returning", kind="button", gen=7, return_started_at="", step=step)
    svc._out_step(step, 300)


async def test_the_return_entered_with_its_own_attempt_tells_after_the_hundred_and_first(mv, tg):
    svc = mv.svc
    _returning(svc, "back_req")
    await rsvactions.run(svc._return_without_replica())
    assert tg.takes == 1 and svc.rsv_get("rsv_out")["step"] == "take_tg"
    assert await _until_told(svc, tg) == 101
    assert [(e.role, e.urgency) for e in _stuck(tg)] == [("admin", "critical")]


async def test_the_return_after_the_restart_tells_after_the_hundredth(mv, tg):
    svc = mv.svc
    _returning(svc, "restart")
    assert svc.reserve_return_after_restart() is True
    assert await _until_told(svc, tg) == 100


async def test_the_return_tells_once_however_long_telegram_stays_away(mv, tg):
    svc = mv.svc
    _returning(svc, "restart")
    svc.reserve_return_after_restart()
    assert await _until_told(svc, tg)
    for _ in range(150):
        await rsvactions.run(svc.reserve_out_tick())
    assert len(_stuck(tg)) == 1, eventkit.said(svc)


async def test_a_stuck_webhook_is_retried_without_telling(mv, tg, monkeypatch):
    svc = mv.svc
    rm.go_away(svc)
    monkeypatch.setattr(svc, "_webhook_stuck", lambda out, now: True)
    for _ in range(150):
        await rsvactions.run(svc.reserve_out_tick())
    assert tg.takes >= 100 and not _stuck(tg)


async def test_the_pult_is_retried_without_telling(mv, tg):
    for _ in range(150):
        await rsvactions.run([("pult_take",)])
    assert tg.takes == 150 and not _stuck(tg)


async def _until_more(svc, fake, before: int, limit: int = 130) -> int:
    """Такты до следующего уведомления; номер попытки этого эпизода, после которой оно пришло."""
    start = fake.takes
    for _ in range(limit):
        await rsvactions.run(svc.reserve_out_tick())
        if len(_stuck(fake)) > before:
            return fake.takes - start
    return 0


async def test_the_next_return_with_telegram_away_tells_again(mv, tg):
    """Второй возврат через перезапуск, Telegram снова недоступен: счёт — по эпохе
    возврата, а не продолжение прежнего (прежде он шёл дальше сотни и молчал всегда)."""
    svc = mv.svc
    _returning(svc, "restart")
    svc.reserve_return_after_restart()
    first = svc.db.jrn_meta()["epoch"]
    assert await _until_more(svc, tg, 0) == 100
    tg.ok = True
    await rsvactions.run(svc.reserve_out_tick())
    assert svc.rsv_get("rsv_out")["step"] == "record_back", "Telegram ответил — возврат дальше"
    tg.ok = False
    _returning(svc, "restart")
    svc.reserve_return_after_restart()
    assert svc.db.jrn_meta()["epoch"] != first, "условие: второй возврат — другая эпоха"
    assert await _until_more(svc, tg, 1) == 100
    assert len(_stuck(tg)) == 2


async def test_a_restart_in_the_middle_of_the_step_does_not_tell_twice(mv, tg):
    svc = mv.svc
    _returning(svc, "restart")
    svc.reserve_return_after_restart()
    assert await _until_more(svc, tg, 0)
    rsvactions.setup(FakeBot(), svc, tg=tg)                   # новый процесс: счёт модуля в памяти пуст
    assert svc.reserve_return_after_restart() is True
    for _ in range(150):
        await rsvactions.run(svc.reserve_out_tick())
    assert len(_stuck(tg)) == 1, "тот же эпизод — второе уведомление после перезапуска"
