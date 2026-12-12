"""Договор `gw.ask` как данные: пометки правил, перечень операций, порядок очереди, записи каталога событий.

Цена ошибки: вопрос на шлюзе нельзя ответить из чата бота шлюза или с терминала (`sudo awg-bot ask` у шлюза без
бота), либо его можно позвать с провода тем, кому нельзя; сообщение вопроса в чате не сворачивается, когда вопрос
снят, — администратор отвечает на то, чего уже нет.
"""
from __future__ import annotations

import tomllib

import pytest

from awgbot.agent.access.model import ADMINS, ON_HOST, rule_of
from awgbot.agent.gw.ask import api, model
from awgbot.agent.gw.ask import needs
from awgbot.proto.ops import kind_of
from tests5.kit.events import CATALOG_PATH

from ._make import CLOSED, PENDING


def _catalog() -> dict:
    return tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def test_the_queue_order_is_link_uplink_admin_mail_then_the_settings_copy():
    """Порядок очереди — ключи линка первыми: без линка не применится ничего из остального."""
    assert model.ORDER == ("link", "uplink", "admin", "mail", "keep_dev", "keep_same"), model.ORDER
    assert set(model.ORDER) == set(model.Section.__args__), "раздел вне очереди или очередь называет лишнее"


@pytest.mark.parametrize("op", ["questions", "answer"])
def test_the_human_operations_are_for_the_admin_from_the_chat_and_the_terminal_of_the_gateway(op):
    """Правило договора — администратор из чата и с хоста (`ON_HOST`): договор агента от экранов не растёт, хотя
    глагола терминала для ответа нет."""
    r = rule_of(getattr(api.Api, op))
    assert r is not None and r.roles == ADMINS and r.via == ON_HOST, r
    assert "cli" in r.via and "telegram" in r.via


@pytest.mark.parametrize("op", ["asked", "closed", "announce"])
def test_the_owner_side_operations_are_in_process_only(op):
    """Выпустить «вопрос ждёт» или «вопрос снят» с провода нельзя никому — только владельцы в своём процессе."""
    r = rule_of(getattr(api.Api, op))
    assert r is not None and not r.roles and not r.anyone, r


def test_answer_is_a_long_action_and_questions_a_read():
    assert kind_of(api.Api.questions) == "read"
    assert kind_of(api.Api.answer) == "act"


def test_the_gateway_serves_exactly_the_five_operations():
    assert api.SERVED == {"gateway": frozenset({"questions", "answer", "asked", "closed", "announce"})}


def test_the_asker_port_has_the_three_methods():
    names = {n for n in vars(needs.Asker) if not n.startswith("_")}
    assert names == {"sections", "pending", "answer"}, names


def test_the_refusal_codes_are_stale_and_applying():
    assert model.STALE == "stale" and model.APPLYING == "applying"
    assert set(model.CloseHow.__args__) == {"answered", "server", "hand", "superseded", "expired"}


def test_the_pending_event_is_owned_by_the_module_and_updates_one_message_per_section():
    rec = _catalog()[PENDING]
    assert rec["owner"] == "agent.gw.ask" and rec["side"] == "gateway"
    assert rec["live"] == "q:{section}" and set(rec["fields"]) == {"section"}


def test_the_closed_event_clears_the_thread_and_ends_the_live_message():
    """Снятый вопрос сворачивает своё сообщение в чате: `clears` и `live_end` в записи каталога."""
    rec = _catalog()[CLOSED]
    assert rec["owner"] == "agent.gw.ask"
    assert rec["live"] == "q:{section}" and rec["clears"] is True and rec["live_end"] is True
    assert set(rec["fields"]) == {"section", "how"}


def test_the_module_has_no_settings():
    assert model.SETTINGS == ()
