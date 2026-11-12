"""Такт пробы фильтра входа: будильник на срок, итог — пока не доставлен,
итог выключения фильтра из чата — ближайшим тактом без очереди в памяти.

Цена ошибки: итог по сроку приходит до 15 с позже срока (будильника нет) или
будильник в прошлом зовёт такт без паузы; итог, который не дошёл до чата,
пропадает (отметку поставил такт, а не доставка); итог выключения теряется
или приходит дважды.

Служба хоста — подставная на уровне порта модуля (как в test_fwtrial.py), база,
сервисы и планировщик — настоящие (его задания зовутся напрямую), Telegram —
`fake_bot` с настоящей отправкой уведомлений.
"""
from __future__ import annotations

import types

import pytest

from awgbot.common import config
from awgbot.domain import fwtrial
from awgbot.domain.notices import firewall as notes
from awgbot.runtime import scheduler
from awgbot.runtime.scheduler import setup_scheduler
from tests.integration import test_fwtrial as _ft
from tests.integration.test_fwtrial import _age, _msg, _start

world, svc = _ft.world, _ft.svc                           # фикстуры — общие с test_fwtrial.py
pytestmark = pytest.mark.integration

ALARM = "fw_trial_alarm"


@pytest.fixture()
def sched(svc, fake_bot):
    s = setup_scheduler(svc, fake_bot, svc.db)
    return types.SimpleNamespace(s=s, tick=s.get_job("fw_trial").func, bot=fake_bot)


def _sends(bot) -> int:
    return len([r for r in bot.records if r[0] == "send_message"])


async def test_the_alarm_is_set_for_the_term_of_a_running_trial_and_removed_without_one(sched, svc, world):
    await sched.tick()
    assert sched.s.get_job(ALARM) is None, "пробы нет — будильника нет"
    _start(world, seconds=180)
    await sched.tick()
    alarm = sched.s.get_job(ALARM)
    assert alarm is not None, "идущая проба — без будильника на срок"
    assert alarm.trigger.run_date == svc.firewall_trial_due()
    due = svc.agent.firewall.clock.parse(svc.agent.firewall.trial().until)
    assert (alarm.trigger.run_date - due).total_seconds() == 2, "будильник — через две секунды после срока"
    assert alarm.func.__wrapped__ is sched.s.get_job("fw_trial").func.__wrapped__, "будильник зовёт не тот такт"
    fwtrial.rollback(world.db, 1, by={"channel": "ssh", "user": "admin"})
    await sched.tick()
    assert sched.s.get_job(ALARM) is None, "проба кончилась — будильник остался"


async def test_a_trial_past_its_term_with_a_silent_host_service_gets_no_alarm(sched, svc, world):
    """Срок вышел, а служба хоста молчит — запись не закрыть: будильник в прошлом
    звал бы такт без паузы, а частый такт и так придёт."""
    _start(world, seconds=180)
    await sched.tick()
    assert sched.s.get_job(ALARM) is not None
    _age(world, past=True)
    world.core.refuse = _ft.nftguard.GuardError("молчит")
    await sched.tick()
    assert fwtrial.current(world.db) is not None
    assert sched.s.get_job(ALARM) is None


async def test_the_outcome_is_told_by_its_delivery_not_by_the_tick(sched, svc, world, monkeypatch):
    """Итог не дошёл до Telegram — следующий такт отдаёт его снова; дошёл — больше не отдаёт."""
    _start(world)
    _msg(world, 777)
    _age(world, past=True)
    down = {"v": True}
    real = sched.bot.send_message

    async def send_message(chat_id, text, reply_markup=None, **kw):
        if down["v"]:
            raise RuntimeError("Telegram недоступен")
        return await real(chat_id, text, reply_markup=reply_markup, **kw)
    monkeypatch.setattr(sched.bot, "send_message", send_message)
    await sched.tick()
    assert fwtrial.last(world.db)["outcome"] == fwtrial.EXPIRED and fwtrial.last(world.db)["told"] is False
    await sched.tick()
    assert _sends(sched.bot) == 0 and fwtrial.last(world.db)["told"] is False
    down["v"] = False
    await sched.tick()
    assert _sends(sched.bot) == 1 and fwtrial.last(world.db)["told"] is True
    await sched.tick()
    assert _sends(sched.bot) == 1, "доставленный итог пришёл второй раз"


async def test_switching_off_during_a_trial_hands_its_outcome_to_the_next_tick(sched, svc, world, monkeypatch):
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    _start(world, allow=["203.0.113.7/32", "198.51.100.9/32"])
    _msg(world, 555)
    svc.firewall_disable()
    done = fwtrial.last(world.db)
    assert fwtrial.current(world.db) is None and done["outcome"] == fwtrial.ROLLED, "выключение не сняло пробу сразу"
    assert done["ended_by"] == {"channel": fwtrial.BOT}
    assert "_fw_trial_pending" not in svc.__dict__
    sent: list = []

    async def send_notifications(bot, items):
        sent.extend(items)
        for n in items:
            n.on_sent()
    monkeypatch.setattr(scheduler, "send_notifications", send_notifications)
    await sched.tick()
    (note,) = sent
    assert note.text == notes.off_outcome(done) and note.variant == "cancelled"
    assert ("delete_message", config.ADMIN_ID, 555) in sched.bot.records
    await sched.tick()
    assert len(sent) == 1, "итог выключения пришёл второй раз"


async def test_two_trials_switched_off_between_ticks_are_both_told(sched, svc, world, monkeypatch):
    """Выключили при пробе, тут же начали вторую и выключили снова — раньше, чем прошёл такт:
    оба итога приходят, по одному за такт, второй первого не затирает."""
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    for msg in (555, 556):
        _start(world, allow=["203.0.113.7/32", "198.51.100.9/32"])
        _msg(world, msg)
        svc.firewall_disable()
        world.store["app.firewall.enabled"] = True
    sent: list = []

    async def send_notifications(bot, items):
        sent.extend(items)
        for n in items:
            n.on_sent()
    monkeypatch.setattr(scheduler, "send_notifications", send_notifications)
    for _ in range(3):
        await sched.tick()
    assert len(sent) == 2, f"итогов выключения — {len(sent)}, а проб снято две"
    for msg in (555, 556):
        assert ("delete_message", config.ADMIN_ID, msg) in sched.bot.records
