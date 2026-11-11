"""Планировщик: исход проверки входа, кончившейся без человека, — в чат.

Цена ошибки: итог не пришёл — администратор думает, что фильтр включён, а он
вернулся к прежнему по сроку; итог пришёл без звука — его не заметят;
сообщение проверки осталось — под ним кнопка отката к тому, чего уже нет.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.runtime import scheduler
from awgbot.runtime.scheduler import setup_scheduler

pytestmark = pytest.mark.e2e


@pytest.fixture()
def sent(monkeypatch):
    got: list = []

    async def send_notifications(bot, notes):
        got.extend(notes)
    monkeypatch.setattr(scheduler, "send_notifications", send_notifications)
    return got


async def test_the_outcome_comes_with_sound_and_the_check_message_goes(fake_bot, sent):
    await scheduler.firewall_trial_done(fake_bot, {"text": "Изменения <b>не применены</b>", "msg": 555})
    (note,) = sent
    assert note.tg_id == config.ADMIN_ID and note.text == "Изменения <b>не применены</b>"
    assert note.force_sound is True, "итог проверки входа пришёл без звука"
    assert ("delete_message", config.ADMIN_ID, 555) in fake_bot.records


async def test_a_message_that_cannot_be_deleted_loses_its_buttons(fake_bot, sent, monkeypatch):
    async def refuse(chat_id, message_id, **kw):
        raise RuntimeError("message can't be deleted for everyone")
    monkeypatch.setattr(fake_bot, "delete_message", refuse)
    await scheduler.firewall_trial_done(fake_bot, {"text": "итог", "msg": 555})
    assert len(sent) == 1
    assert ("edit_markup", config.ADMIN_ID, 555) in fake_bot.records, "кнопка отката осталась под сообщением"


async def test_neither_delete_nor_edit_is_not_a_crash(fake_bot, sent, monkeypatch):
    async def refuse(*a, **kw):
        raise RuntimeError("Telegram недоступен")
    monkeypatch.setattr(fake_bot, "delete_message", refuse)
    monkeypatch.setattr(fake_bot, "edit_message_reply_markup", refuse)
    await scheduler.firewall_trial_done(fake_bot, {"text": "итог", "msg": 555})
    assert len(sent) == 1


async def test_without_a_message_number_nothing_is_deleted(fake_bot, sent):
    await scheduler.firewall_trial_done(fake_bot, {"text": "итог", "msg": 0})
    assert len(sent) == 1
    assert not [r for r in fake_bot.records if r[0] in ("delete_message", "edit_markup")]


def _job(services, bot, job_id="fw_trial"):
    return setup_scheduler(services, bot, services.db).get_job(job_id)


async def test_the_trial_tick_hands_the_outcome_to_the_chat_once(services, fake_bot, monkeypatch):
    outcomes = [{"text": "итог", "msg": 7}, None]
    monkeypatch.setattr(services, "firewall_trial_tick", lambda: outcomes.pop(0))
    done: list = []

    async def trial_done(bot, d):
        done.append(d)
    monkeypatch.setattr(scheduler, "firewall_trial_done", trial_done)
    job = _job(services, fake_bot).func
    await job()
    await job()
    assert done == [{"text": "итог", "msg": 7}], "такт без исхода что-то прислал, или исход не дошёл"


async def test_a_failing_tick_is_not_a_crash(services, fake_bot, monkeypatch):
    def boom():
        raise RuntimeError("core молчит")
    monkeypatch.setattr(services, "firewall_trial_tick", boom)
    done: list = []

    async def trial_done(bot, d):
        done.append(d)
    monkeypatch.setattr(scheduler, "firewall_trial_done", trial_done)
    await _job(services, fake_bot).func()
    assert done == []


def test_the_trial_tick_is_frequent_and_jittered(services, fake_bot):
    """Оборванная проба (перезапуск службы хоста) закрывается ближайшим тактом, а не
    у срока: такт — 10–15 с, а не такт монитора в минуты."""
    trig = _job(services, fake_bot).trigger
    assert trig.interval.total_seconds() == 10 and trig.jitter == 5


async def test_the_monitor_no_longer_asks_about_the_trial(services, fake_bot, monkeypatch):
    """Исход пробы узнаёт один такт: два параллельных опроса прислали бы итог дважды."""
    monkeypatch.setattr(services, "firewall_trial_tick", lambda: pytest.fail("монитор опросил пробу"))
    seen: list = []
    monkeypatch.setattr(services, "firewall_open_notes", lambda: seen.append("open") or [])
    await _job(services, fake_bot, "monitor").func()
    assert seen == ["open"]
