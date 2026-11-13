"""E2E: объявление с продлением даёт дни один раз. Рассылка, оборванная
перезапуском и собранная заново (те же профили, те же дни), уходит с теми же
шапками, а дней второй раз не добавляет; дошедшая до конца рассылка отметку
снимает — следующее такое же объявление продлевает снова; давняя отметка
настоящее продление не съедает. Рассылка, которой некому уйти, паузы повтора
не держит.

Цена ошибки: перезапуск посреди рассылки — и выбранные профили получают N
дней дважды; отметка, не снятая после конца, — следующее продление молча
пропадает; пауза после «некому» — администратор, поправивший выбор, ждёт.
"""
from __future__ import annotations

import datetime
import json
import time

import pytest

from tests.conftest import FakeCallback, FakeMessage, FakeState
from awgbot.bot.handlers.admin import broadcast as admin_h
from awgbot.bot.handlers.admin.broadcast import once, targets
from awgbot.util import timeutil
import awgbot.common.config as cfg

pytestmark = pytest.mark.e2e


def _as_admin(services):
    """Обработчик объявления, позванный напрямую, — как его зовёт диспетчер: клиент агента от
    администратора (участник с ролью — как после старта службы), хранилище бота, мост к главной."""
    from tests.botagent import Thin
    services.ensure_admin_client()
    return Thin(services, cfg.ADMIN_ID, role="admin")


class _Restart(Exception):
    """Процесс умер посреди рассылки."""


@pytest.fixture()
def sent(monkeypatch):
    """Что уходило в рассылку: шапки по адресатам; `die` — следующая рассылка обрывается."""
    log = {"by_tg": [], "die": False}

    async def broadcast(bot, tg_ids, text, photos, by_tg):
        log["by_tg"].append(dict(by_tg or {}))
        if log["die"]:
            log["die"] = False
            raise _Restart()
        return len(tg_ids), []

    monkeypatch.setattr(admin_h, "broadcast", broadcast)
    return log


async def _send(services, fake_bot, data):
    admin_h._last_broadcast_at.clear()                   # память процесса — с нуля, как после перезапуска
    state = FakeState()
    await state.set_data(dict(data))
    nav = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=fake_bot)
    cb = FakeCallback(message=nav, user_id=cfg.ADMIN_ID, bot=fake_bot)
    await _as_admin(services)(admin_h.broadcast_send, cb, state)


def _end(services, cid):
    return timeutil.parse_iso(services.db.get_client(cid).period_end)


async def test_a_broadcast_cut_by_a_restart_and_sent_again_gives_the_days_once(services, make_active_client,
                                                                              fake_bot, sent):
    a = make_active_client("Анна", tg_id=9201)
    old = _end(services, a.id)
    data = {"targets": [a.id], "extend": True, "days": 7, "text": "DUMMY"}
    sent["die"] = True
    with pytest.raises(_Restart):
        await _send(services, fake_bot, data)
    assert _end(services, a.id) == old + datetime.timedelta(days=7)
    await _send(services, fake_bot, data)
    assert _end(services, a.id) == old + datetime.timedelta(days=7), "повтор рассылки продлил второй раз"
    assert sent["by_tg"][1] == sent["by_tg"][0], "повтор ушёл не с теми же шапками"
    assert services.db.get_state(once.KEY) == "", "дошедшая рассылка отметку не сняла"


async def test_a_finished_broadcast_lets_the_same_one_extend_again(services, make_active_client, fake_bot, sent):
    a = make_active_client("Анна", tg_id=9202)
    old = _end(services, a.id)
    data = {"targets": [a.id], "extend": True, "days": 3, "text": "DUMMY"}
    await _send(services, fake_bot, data)
    await _send(services, fake_bot, data)
    assert _end(services, a.id) == old + datetime.timedelta(days=6)


async def test_other_days_or_other_people_are_a_new_extension(services, make_active_client, fake_bot, sent):
    a = make_active_client("Анна", tg_id=9203)
    b = make_active_client("Борис", tg_id=9204)
    old_a, old_b = _end(services, a.id), _end(services, b.id)
    sent["die"] = True
    with pytest.raises(_Restart):
        await _send(services, fake_bot, {"targets": [a.id], "extend": True, "days": 2, "text": "DUMMY"})
    await _send(services, fake_bot, {"targets": [a.id], "extend": True, "days": 5, "text": "DUMMY"})
    await _send(services, fake_bot, {"targets": [b.id], "extend": True, "days": 2, "text": "DUMMY"})
    assert _end(services, a.id) == old_a + datetime.timedelta(days=7)
    assert _end(services, b.id) == old_b + datetime.timedelta(days=2)


async def test_a_mark_older_than_its_window_does_not_eat_a_real_extension(services, make_active_client,
                                                                          fake_bot, sent):
    a = make_active_client("Анна", tg_id=9205)
    old = _end(services, a.id)
    data = {"targets": [a.id], "extend": True, "days": 4, "text": "DUMMY"}
    sent["die"] = True
    with pytest.raises(_Restart):
        await _send(services, fake_bot, data)
    mark = json.loads(services.db.get_state(once.KEY))
    mark["at"] = timeutil.to_iso(timeutil.now() - once.FRESH - datetime.timedelta(minutes=1))
    services.db.set_state(once.KEY, json.dumps(mark))
    await _send(services, fake_bot, data)
    assert _end(services, a.id) == old + datetime.timedelta(days=8)


async def test_the_days_and_the_mark_are_one_transaction(services, make_active_client, monkeypatch):
    """Продление отказало — отметки нет: повтор продлит."""
    a = make_active_client("Анна", tg_id=9206)
    real = services.agent.subscription.days_add

    def broken(ids, days):
        real(ids, days)
        raise RuntimeError("DUMMY-after-write")

    monkeypatch.setattr(services.agent.subscription, "days_add", broken)
    old = _end(services, a.id)
    with pytest.raises(RuntimeError):
        once.extend(services, (a.id,), 3)
    assert _end(services, a.id) == old and not services.db.get_state(once.KEY)


async def test_nobody_to_send_to_holds_no_cooldown(services, fake_bot, sent):
    pending = services.create_client("Ждёт", 1, "year", 0)          # приглашение не принято
    await _send(services, fake_bot, {"targets": [pending.client_id], "text": "DUMMY"})
    assert sent["by_tg"] == []
    assert not targets._on_cooldown((pending.client_id,), time.monotonic())
