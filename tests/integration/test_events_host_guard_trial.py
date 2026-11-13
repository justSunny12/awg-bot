"""Сквозной путь событий хоста: откат сервера сторожем, итог проверки входа, «доступна новая
версия». Место выпуска кладёт событие в настоящую (строгую) очередь, интерфейс Telegram
доставляет его администратору словами прежней функции текста, с прежними кнопками и звуком;
действие после доставки делает то, что прежде делала отметка доставки.

Цена ошибки: после перевода на очередь администратор не узнаёт об отменённом обновлении (или
узнаёт дважды, а метка отката живёт до следующего), итог проверки входа приходит без звука
или повторяется каждые 15 секунд, «⬆️ Обновить» ставит не объявленный тег.
"""
from __future__ import annotations

import json
import types

import pytest

from awgbot.common import config
from awgbot.domain import fwtrial
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration.test_fleet_rolled_notice import AT, _rolled_run
from tests.integration import test_fwtrial as _ft
from tests.integration.test_fwtrial import _age, _msg, _start
from tests.unit import _fleet_common as _fc

fleet = _fc.fleet
world, svc = _ft.world, _ft.svc                           # фикстуры — общие с test_fwtrial.py
pytestmark = pytest.mark.integration


class _Bot:
    """Telegram, который принимает всё и запоминает текст, кнопки и звук."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, str, object, bool]] = []

    async def send_message(self, chat_id, text, reply_markup=None, disable_notification=False, **kw):
        self.sent.append((int(chat_id), text, reply_markup, bool(disable_notification)))
        return types.SimpleNamespace(message_id=len(self.sent), chat=types.SimpleNamespace(id=chat_id))


def _data(markup) -> list[str]:
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def _hide_only(markup) -> bool:
    from awgbot.bot import keyboards as kb
    return _data(markup) == _data(kb.hide_only())


# ── откат сервера сторожем ───────────────────────────────────────────────────

async def test_the_guard_rollback_reads_as_the_former_notice_and_drops_its_mark_when_delivered(fleet):
    from awgbot.domain.notices import fleet as notes_
    _rolled_run(fleet)
    fleet.s.fleet_on_start()
    bot = _Bot()
    await eventkit.deliver(fleet.s, bot)
    [(chat, text, markup, silent)] = bot.sent
    assert (chat, text) == (int(config.ADMIN_ID), notes_.server_rolled_back("v3.5.0", "3.4.0")), text
    assert silent is True and _hide_only(markup)
    assert not fleet.s.fleet_rolled_pending() and eventkit.queued(fleet.s) == []


def test_the_action_drops_only_the_mark_of_its_own_moment(fleet):
    """Действие после доставки берёт момент метки из поля события: метку следующего отката,
    легшую за время доставки, не трогает ни доставка, ни отказ адресата."""
    _rolled_run(fleet)
    fleet.s.fleet_on_start()
    [event] = eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back)
    assert event.fields["mark"] == AT
    (fleet.tmp / "update-rolled-back").write_text(
        json.dumps({"version": "3.6.0", "prev": "3.4.0", "at": "DUMMY-later"}), encoding="utf-8")
    assert eventkit.ack(fleet.s, event, "failed_other")
    assert fleet.s.fleet_rolled_pending(), "отказ адресата снял метку следующего отката"


# ── итог проверки входа ──────────────────────────────────────────────────────

async def test_an_expired_trial_reads_as_the_former_outcome_with_sound_and_only_hide(svc, world):
    from awgbot.domain.notices import firewall as notes
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    _start(world, allow=["203.0.113.7/32", "198.51.100.9/32"])
    _msg(world, 777)
    _age(world, past=True)
    assert svc.firewall_trial_tick() == {"msg": 777}
    rec = fwtrial.last(world.db)
    [event] = eventkit.queued(svc, ev.evt_firewall_rolled_back)
    assert event.fields == {"trial": 1, "returned": ["198.51.100.9/32"]}, event.fields
    bot = _Bot()
    await eventkit.deliver(svc, bot)
    [(chat, text, markup, silent)] = bot.sent
    assert (chat, text) == (int(config.ADMIN_ID), notes.trial_outcome(fwtrial.EXPIRED, rec)), text
    assert silent is False and _hide_only(markup)
    assert fwtrial.last(world.db)["told"] is True and svc.firewall_trial_tick() is None


async def test_a_trial_cut_short_is_one_event_however_many_ticks_pass(svc, world):
    """Канал молчит: такт отдаёт итог каждые 15 с (убрать сообщение о начале), событие —
    одно; адресату не доставить — итог считается сказанным (повтор этого не исправит): такт его
    больше не отдаёт и второго события нет."""
    _start(world)
    _age(world, past=False)
    for _ in range(3):
        assert svc.firewall_trial_tick() == {"msg": 0}
    [event] = eventkit.queued(svc)
    assert (event.kind, event.variant, event.fields) == (ev.evt_firewall_rolled_back, "cut", {"trial": 1})
    assert eventkit.ack(svc, event, "failed_other")
    assert svc.firewall_trial_tick() is None and eventkit.queued(svc) == []


async def test_a_trial_cancelled_by_disabling_reads_as_the_former_outcome(svc, world, monkeypatch):
    from awgbot.domain.notices import firewall as notes
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    _start(world, allow=["203.0.113.7/32", "198.51.100.9/32"])
    _msg(world, 555)
    svc.firewall_disable()
    rec = fwtrial.last(world.db)
    assert svc.firewall_trial_tick() == {"msg": 555}
    bot = _Bot()
    await eventkit.deliver(svc, bot)
    [(chat, text, markup, silent)] = bot.sent
    assert (chat, text) == (int(config.ADMIN_ID), notes.off_outcome(rec)), text
    assert silent is False and _hide_only(markup)


async def test_a_confirmation_the_process_did_not_finish_is_told_as_confirmed(svc, world):
    """Подтверждение начато и настройки уже его, а процесс упал до постановки: такт закрывает
    пробу подтверждённой — событие «изменения подтверждены», прежними словами итога."""
    from awgbot.agent.firewall import _trial
    from awgbot.domain.notices import firewall as notes
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    _start(world, allow=["203.0.113.7/32", "198.51.100.9/32"])
    rec = fwtrial.current(world.db)
    rec["phase"] = _trial.CONFIRMING
    world.db.set_state(fwtrial.KEY, json.dumps(rec))
    world.store["app.firewall.ssh_allow"] = ["203.0.113.7/32", "198.51.100.9/32"]
    _age(world, past=True)
    assert svc.firewall_trial_tick() == {"msg": 0}
    done = fwtrial.last(world.db)
    assert done["outcome"] == fwtrial.CONFIRMED, done
    [event] = eventkit.queued(svc)
    assert (event.kind, event.variant, event.urgency) == (ev.evt_firewall_change_confirmed, "", "critical")
    assert event.fields["trial"] == 1 and event.fields["allow"] == ["203.0.113.7/32", "198.51.100.9/32"]
    bot = _Bot()
    await eventkit.deliver(svc, bot)
    [(chat, text, markup, silent)] = bot.sent
    assert text == notes.trial_outcome(fwtrial.CONFIRMED, done), text
    assert silent is False and _hide_only(markup) and svc.firewall_trial_tick() is None


# ── «доступна новая версия» ──────────────────────────────────────────────────

async def test_the_update_offer_reads_as_the_former_notice_with_its_buttons(services, monkeypatch):
    from awgbot.bot import keyboards as kb
    from awgbot.bot import texts
    from awgbot.runtime.scheduler import notify_update_available
    monkeypatch.setattr(services, "fleet_release", lambda: "v9.9.8", raising=False)
    bot = _Bot()
    nxt = types.SimpleNamespace(tag="v9.9.9", body="- DUMMY")
    await notify_update_available(bot, services, nxt)
    [event] = eventkit.queued(services, ev.evt_softwareUpdate_available)
    assert event.fields["version"] == "9.9.9" and event.fields["installed"] == "9.9.8", event.fields
    await eventkit.deliver(services, bot)
    [(chat, text, markup, _silent)] = bot.sent
    assert (chat, text) == (int(config.ADMIN_ID), texts.update_available("v9.9.9", "- DUMMY", installed="v9.9.8"))
    assert _data(markup) == _data(kb.update_notify("v9.9.9")), "«⬆️ Обновить» ставит не объявленный тег"
