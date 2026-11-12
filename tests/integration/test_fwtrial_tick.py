"""Проверка входа и частый такт: оборванная проба закрывается ближайшим тактом.

Служба хоста перезапустилась посреди пробы (`kill -9`, обновление) — пробная
таблица снята за секунды, а запись пробы в базе ещё говорит «идёт». Такт
пробы (задание планировщика `fw_trial`, 10–15 с) узнаёт это у службы хоста и
закрывает пробу итогом «прервано другим действием»: сообщение с кнопками
заменяется итогом один раз. Срок вышел — итог прежний, «не получено
подтверждение». Без записи пробы такт у службы хоста ничего не спрашивает.

Цена ошибки: до срока (минуты) под сообщением висит «✅ Подтвердить», которое
ничего не подтверждает, а итог называет не ту причину; итог дважды — ложная
тревога; опрос службы хоста каждые 10 секунд без пробы — лишняя работа на
каждом такте.

Служба хоста — подставная на уровне порта модуля (как в test_fwtrial.py),
база и сервисы — настоящие, планировщик — настоящий (его задание зовётся
напрямую), Telegram — `fake_bot`.
"""
from __future__ import annotations

import types

import pytest

from awgbot.common import config
from awgbot.domain import fwtrial
from awgbot.proto import events as ev
from awgbot.runtime import scheduler
from awgbot.runtime.scheduler import setup_scheduler
from tests import eventkit
from tests.integration import test_fwtrial as _ft
from tests.integration.test_fwtrial import _age, _msg, _start

world, svc = _ft.world, _ft.svc                           # фикстуры — общие с test_fwtrial.py
pytestmark = pytest.mark.integration


@pytest.fixture()
def tick(svc, world, fake_bot, monkeypatch):
    """Такт пробы и всё, что он сделал: уведомления, вызовы службы хоста."""
    sent: list = []

    async def send_notifications(bot, notes):
        sent.extend(notes)
        for n in notes:                    # доставлено — как у настоящей отправки
            if n.on_sent is not None:
                n.on_sent()
    monkeypatch.setattr(scheduler, "send_notifications", send_notifications)
    asked: list = []                       # вопросы службе хоста о пробе — от такта
    in_tick: list = []
    from awgbot.domain.services import agentports_firewall
    real = agentports_firewall._Core.host_state

    def host_state(self):
        if in_tick:
            asked.append(1)
        return real(self)
    monkeypatch.setattr(agentports_firewall._Core, "host_state", host_state)
    job = setup_scheduler(svc, fake_bot, svc.db).get_job("fw_trial").func

    async def run():
        in_tick.append(1)
        try:
            await job()
        finally:
            in_tick.clear()
    return types.SimpleNamespace(run=run, sent=sent, asked=asked, bot=fake_bot)


def _deleted(bot) -> list:
    return [r for r in bot.records if r[0] in ("delete_message", "edit_markup")]


async def test_a_trial_cut_before_its_term_is_closed_on_the_next_tick_as_cut(tick, world):
    _start(world, seconds=180)
    _msg(world, 555)
    await tick.run()
    assert tick.sent == [] and fwtrial.current(world.db) is not None, "проба идёт — сообщать не о чем"
    world.core.left = 0                    # служба хоста перезапустилась: пробы в ядре нет, срок не вышел
    await tick.run()
    (note,) = tick.sent
    assert eventkit.names([note]) == [ev.name(ev.evt_firewall_rolled_back, "cut")], note.text
    assert note.force_sound is True
    assert fwtrial.current(world.db) is None and fwtrial.last(world.db)["outcome"] == fwtrial.CUT
    assert _deleted(tick.bot) == [("delete_message", config.ADMIN_ID, 555)], "сообщение с кнопками не заменено итогом"
    await tick.run()
    await tick.run()
    assert len(tick.sent) == 1 and len(_deleted(tick.bot)) == 1, "итог пришёл второй раз"


async def test_a_trial_whose_term_ran_out_is_expired_as_before(tick, world):
    _start(world)
    _msg(world, 777)
    _age(world, past=True)
    await tick.run()
    (note,) = tick.sent
    assert eventkit.names([note]) == [ev.name(ev.evt_firewall_rolled_back, "expired")], note.text
    assert fwtrial.last(world.db)["outcome"] == fwtrial.EXPIRED
    assert _deleted(tick.bot) == [("delete_message", config.ADMIN_ID, 777)]


async def test_without_a_trial_the_tick_does_not_ask_the_host_service(tick, world):
    for _ in range(3):
        await tick.run()
    assert tick.asked == [] and tick.sent == [], "без пробы такт спросил службу хоста"
    _start(world)
    await tick.run()
    assert tick.asked == [1], "идущую пробу такт у службы хоста не проверил"
