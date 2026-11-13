"""Вопрос сервера человеку на шлюзе — событием очереди «вопрос ждёт ответа».

Вопросы (раздел документа, ключи линка, настройки из резервной копии) — состояние агента, а не
сообщения: событие говорит человеку, что вопрос ждёт его. Клиент канала выпускает его там, где вопрос
повис по слову сервера; старт процесса — о висящих вопросах, о которых очередь ещё не говорит;
ответ любым путём (чат бота шлюза, терминал, снятие ручной правкой, снятие сервером) снимает нить
раздела. В чате бота шлюза событие открывает живое меню (первый вопрос очереди), без своего канала —
ждёт в терминале и в счётчике снимка.

Цена ошибки: вопрос без события у шлюза без бота — человек о нём не узнает (терминал и карточка
сервера молчат); событие, пережившее ответ, — «непрочитанное» на сервере и в терминале, которого нет;
событие, открывающее меню на каждом старте, — шум; второе живое меню поверх первого — два набора
кнопок к одной очереди.

Агент — настоящий (`GatewayServices`) на подставном хосте теста документа; очередь — его,
строгая; Telegram — двойник `fake_bot`.
"""
from __future__ import annotations

import logging
import time
from datetime import timezone

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.methods import SendMessage

import awgbot.common.config as cfg
from awgbot.agent.gw import _question
from awgbot.agent.gw.cfg._rksearch import SEARCH_SECONDS
from awgbot.agent.gw.channel import _ports
from awgbot.bot import notifier, texts
from awgbot.bot.events.adapter import Adapter
from awgbot.bot.handlers import gateway as gh
from awgbot.proto import events as ev
from awgbot.render import events as render_events
from awgbot.render.gateway import own as own_words
from awgbot.runtime import linkclient
from tests import eventkit
from tests import gwbotkit
from tests.e2e import test_gateway_cfg_ui as cu
from tests.e2e import test_gateway_confirm_ui as lu
from tests.unit import test_gw_cfg_apply as _apply
from awgbot.domain.gateway.agentmods import gw

pytestmark = pytest.mark.e2e

KIND = ev.evt_gateway_question_pending
conf_dir = _apply.conf_dir
host = _apply.host
svc = lu.svc
KEEP_ITEMS = {"conf": {"quiet_hours.quiet_hours_start": 18}, "fw": {}}


def _waiting(svc) -> list[str]:
    """Разделы ждущих событий вопроса по порядку выпуска."""
    return [str(e.fields["section"]) for e in eventkit.queued(svc, KIND)]


def _last_state(svc, section: str) -> str:
    rows = [e for e in svc.agent.events.recent(50, "gateway_question") if e.thread == _question.thread(section)]
    return rows[-1].state if rows else ""


def _mail_asked(svc) -> None:
    """Почта сервера отличается от своей: вопрос повис (документ применён напрямую — события нет)."""
    cu._own_mail(svc)
    svc.apply_cfg(_apply._doc(mail=_apply.MAIL))
    assert "mail" in svc.cfg_questions()


def _keep_asked(svc, why: str = "restore") -> str:
    res = svc.keep_back_in({"why": why, "items": KEEP_ITEMS, "hash": f"h-{why}"})
    assert res["action"] == "ask", res
    return res["section"]


@pytest.fixture()
def paced(monkeypatch):
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)


def _adapter(svc, fake_bot, **kw) -> Adapter:
    async def question(e) -> bool:
        return await gh.show_question_event(fake_bot, svc, cfg.ADMIN_ID, str(e.fields.get("section") or ""))
    return Adapter(fake_bot, svc, tz=lambda: timezone.utc, live={KIND: question}, **kw)


def _sent(fake_bot) -> list[str]:
    return [r[2] for r in fake_bot.records if r[0] == "send_message"]


# ── выпуск: три места клиента канала ─────────────────────────────────────────

async def test_a_document_question_is_an_event(svc, host):
    cu._own_mail(svc)
    client = linkclient.LinkClient(svc)
    await client._apply_cfg(_apply._doc(mail=_apply.MAIL))
    assert _waiting(svc) == ["mail"]
    [row] = eventkit.queued(svc, KIND)
    assert row.role == "admin" and row.thread == _question.thread("mail")


async def test_link_keys_question_is_an_event(svc, host):
    body, _fp = lu._link_next()
    await linkclient.LinkClient(svc)._rekey_next(body)
    assert _waiting(svc) == ["link"]
    await linkclient.LinkClient(svc)._rekey_next(body)       # тот же запрос снова — второго вопроса нет
    assert [e.fields["section"] for e in svc.agent.events.recent(50, "gateway_question")] == ["link"]


async def test_a_settings_copy_question_is_an_event_of_its_kind(svc, host):
    client = linkclient.LinkClient(svc)
    await client._keep_reply({"t": "keep_back", "why": "device", "items": KEEP_ITEMS, "hash": "h-device"})
    assert _waiting(svc) == ["keep_dev"] and svc.cfg_questions() == ["keep_dev"]
    # вопрос сменил вид (после восстановления сервера) — событие прежнего вида снято
    await client._keep_reply({"t": "keep_back", "why": "restore", "items": KEEP_ITEMS, "hash": "h-restore"})
    assert _waiting(svc) == ["keep"] and svc.cfg_questions() == ["keep"]


# ── ответ любым путём снимает нить ───────────────────────────────────────────

def test_a_chat_answer_withdraws_and_the_counter_drops(svc, host):
    _mail_asked(svc)
    _ports.asked(svc, "mail")
    assert svc.agent.attn.field() == 1
    assert gw(svc).cfg.answer("mail", False)["ok"]
    assert _waiting(svc) == [] and _last_state(svc, "mail") == "replaced"
    assert svc.agent.attn.field() == 0


def test_a_terminal_answer_withdraws(svc, host):
    _mail_asked(svc)
    _ports.asked(svc, "mail")
    [q] = [q for q in svc.agent.gw.questions() if q.section == "mail"]
    assert svc.agent.gw.answer("mail", q.server_print, False).state == "ok"
    assert _waiting(svc) == []


def test_a_question_dropped_by_a_manual_edit_withdraws(svc, host):
    _mail_asked(svc)
    _ports.asked(svc, "mail")
    svc.email_save("hand@example.net", "DUMMY-hand", cu.OWN["imap_host"], cu.OWN["imap_port"],
                   cu.OWN["smtp_host"], cu.OWN["smtp_port"])
    assert "mail" not in svc.cfg_questions()
    assert _waiting(svc) == []


def test_a_stale_question_released_from_the_chat_withdraws(svc, host):
    _mail_asked(svc)
    _ports.asked(svc, "mail")
    gw(svc).cfg.release("mail")
    assert _waiting(svc) == []


def test_link_keys_answer_withdraws(svc, host):
    lu._asked(svc)
    _ports.asked(svc, "link")
    assert svc.rekey_answer(True)["state"] == "ready"
    assert _waiting(svc) == []


def test_link_keys_withdrawn_by_the_server_withdraw(svc, host):
    lu._asked(svc)
    _ports.asked(svc, "link")
    assert svc.rekey_cancel({"id": svc.rekey_state()["id"]}) is not None
    assert _waiting(svc) == []


def test_link_keys_expired_withdraw(svc, host):
    lu._asked(svc)
    _ports.asked(svc, "link")
    st = svc.rekey_state()
    st["at"] = time.time() - SEARCH_SECONDS - 60
    svc._rk_save(st)
    assert svc.rekey_tick()["say"] == "expired"
    assert _waiting(svc) == []


def test_a_settings_copy_answer_and_a_server_withdrawal_withdraw(svc, host):
    _ports.asked(svc, _keep_asked(svc))
    assert svc.keep_answer(False)["ok"]
    assert _waiting(svc) == []
    _ports.asked(svc, _keep_asked(svc, "device"))
    assert _waiting(svc) == ["keep_dev"]
    assert svc.keep_ask_drop() is True                        # keep_ok / keep_none сервера
    assert _waiting(svc) == []


# ── старт процесса ───────────────────────────────────────────────────────────

def test_the_start_tells_only_what_the_queue_does_not(svc, host):
    lu._asked(svc)
    assert svc.cfg_announce_questions(False) == ["link"]
    assert svc.cfg_announce_questions(False) == [] and _waiting(svc) == ["link"], "ждущее выпущено второй раз"
    [row] = eventkit.queued(svc, KIND)
    eventkit.ack(svc, row)                                    # меню открыто — доставлено
    assert svc.cfg_announce_questions(False) == [], "показанный вопрос открылся бы на каждом старте"
    assert svc.cfg_announce_questions(True) == ["link"], "после смены бота вопрос не выпущен для нового"


def test_the_start_does_not_repeat_an_undeliverable_question(svc, host):
    lu._asked(svc)
    _ports.asked(svc, "link")
    [row] = eventkit.queued(svc, KIND)
    eventkit.ack(svc, row, "failed_other")
    assert svc.cfg_announce_questions(False) == [] and svc.cfg_announce_questions(True) == ["link"]


def test_the_start_tells_a_new_question_after_the_old_one_was_answered_unread(svc, host):
    """Прежний вопрос решили, пока событие о нём ждало (терминал, шлюз без канала), — нить снята; новый
    вопрос того же раздела без события (выпуск не дошёл до очереди) старт выпускает."""
    lu._asked(svc)
    _ports.asked(svc, "link")
    svc.rekey_answer(False)                                   # отказ: нить снята
    assert _last_state(svc, "link") == "replaced"
    body, _fp = lu._link_next("1b2c3d4e5f6a")
    assert svc.rekey_next_in(body)["ask"] is True
    assert svc.cfg_announce_questions(False) == ["link"]


# ── шлюз без бота: ждёт в терминале и в счётчике, письма нет ─────────────────

def test_without_a_bot_the_question_waits_for_the_terminal(svc, host, monkeypatch, caplog):
    monkeypatch.setattr(cfg, "BOT_TOKEN", "")
    caplog.set_level(logging.INFO, logger="awgbot.runtime.linkclient.common")
    mailed: list = []
    svc.agent.events.mail_by(lambda e: mailed.append(e) or True)
    svc.agent.events.own_channel_by(lambda: False)
    _mail_asked(svc)
    _ports.asked(svc, "mail")
    assert [r.args for r in caplog.records if r.name == "awgbot.runtime.linkclient.common"] == [("mail",)]
    [entry] = svc.agent.eventq.pending().items
    assert entry.name == KIND and entry.text == render_events.plain(own_words.question_pending("mail"))
    assert svc.agent.attn.field() == 1
    assert svc.agent.events.escalate() == 0 and mailed == [], "о вопросе ушло письмо"
    assert gw(svc).cfg.answer("mail", False)["ok"]
    assert svc.agent.attn.field() == 0 and svc.agent.eventq.pending().items == ()


def test_with_a_bot_there_is_no_terminal_line(svc, host, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.runtime.linkclient.common")
    _mail_asked(svc)
    _ports.asked(svc, "mail")
    assert [r for r in caplog.records if r.name == "awgbot.runtime.linkclient.common"] == []


# ── чат бота шлюза: живое меню по событию ────────────────────────────────────

async def test_the_event_opens_the_live_menu(svc, host, fake_bot, paced):
    lu._asked(svc)
    _ports.asked(svc, "link")
    assert await _adapter(svc, fake_bot).tick() == 1
    assert [(r[0], r[1]) for r in fake_bot.records if r[0] == "send_message"] == [("send_message", cfg.ADMIN_ID)]
    assert _sent(fake_bot) == [texts.cfg_question_text(svc.cfg_question("link"))]
    assert _waiting(svc) == [] and _last_state(svc, "link") == "acked"
    assert gwbotkit.mark(svc, "q:link")[0] == cfg.ADMIN_ID, "итог и отзыв не найдут приглашения"


async def test_a_question_already_answered_shows_nothing_and_is_withdrawn(svc, host, fake_bot, paced):
    lu._asked(svc)
    svc.rekey_answer(True)
    _ports.asked(svc, "link")                                 # событие пережило ответ (выпущено после него)
    assert _waiting(svc) == ["link"] and svc.cfg_questions() == []
    await _adapter(svc, fake_bot).tick()
    assert _sent(fake_bot) == [] and _waiting(svc) == [] and _last_state(svc, "link") == "replaced"


async def test_a_second_question_does_not_open_a_second_menu(svc, host, fake_bot, paced):
    _mail_asked(svc)
    lu._asked(svc)
    assert svc.cfg_questions()[:2] == ["link", "mail"]
    _ports.asked(svc, "link")
    _ports.asked(svc, "mail")
    await _adapter(svc, fake_bot).tick()
    first = texts.cfg_question_text(svc.cfg_question("link"))
    # как прежде второй вызов крючка: событие второго раздела снова открывает первый в очереди
    assert _sent(fake_bot) == [first, first], _sent(fake_bot)
    assert texts.cfg_question_text(svc.cfg_question("mail")) not in _sent(fake_bot)
    assert _waiting(svc) == []
    assert svc.cfg_questions()[:2] == ["link", "mail"], "почта ждёт ответа на первый — откроется следом"


@pytest.mark.parametrize("error, waits", [
    (TelegramNetworkError(method=SendMessage(chat_id=1, text="x"), message="DUMMY"), True),
    (TelegramForbiddenError(method=SendMessage(chat_id=1, text="x"), message="DUMMY"), False),
])
async def test_a_failed_menu_is_the_outcome_of_a_failed_message(svc, host, fake_bot, paced, monkeypatch, error,
                                                                waits):
    lu._asked(svc)
    _ports.asked(svc, "link")

    async def refused(*a, **k):
        raise error
    monkeypatch.setattr(fake_bot, "send_message", refused)
    await _adapter(svc, fake_bot).tick()
    assert _waiting(svc) == (["link"] if waits else [])
    assert _last_state(svc, "link") == ("new" if waits else "failed")


async def test_a_closed_gate_keeps_the_question_waiting(svc, host, fake_bot, paced):
    lu._asked(svc)
    _ports.asked(svc, "link")
    assert await _adapter(svc, fake_bot, gate=lambda: False).tick() == 0
    assert fake_bot.records == [] and _waiting(svc) == ["link"]
