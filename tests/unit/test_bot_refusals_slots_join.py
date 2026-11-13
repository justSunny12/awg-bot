"""Слова отказов подключения шлюза командой (bot/texts/refusals/slots.py) — те же, что прежде показывал
экран текстом отказа прежнего слоя.

- номер следующего слота, команда и код: отказ тела идёт с его словами в `data.detail` — всплывашка
  и строка сообщения те же, что из исключения прежнего слоя (строка — с «⚠️» и экранированием, у слов с
  разметкой — как есть, всплывашка — без тегов);
- «такого шлюза нет» без слов (вид заявки без слота) — прежние слова;
- «Команда не выдана — …» после отказа файервола — целиком, а не одни слова файервола;
- токен бота до кода не той формы — слова записи токена.

Цена ошибки: вместо причины («шлюзов не больше», «идёт обновление») человек видит «внутренняя
ошибка» и не знает, что делать.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import model as m
from awgbot.bot.agent.refusal import tag
from awgbot.bot.errors import error_line, error_text
from awgbot.proto.errors import ApiError
from tests.slotsjoinstand import Stand

pytestmark = pytest.mark.unit


def _said(op: str, e: ApiError) -> tuple[str, str]:
    tag(e, op)
    return error_line(e), error_text(e)


def _former(e: ServiceError) -> tuple[str, str]:
    return error_line(e), error_text(e)


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "join.db")
    yield stand
    stand.close()


def _both(st, op, body_call, contract_call):
    """(слова прежнего исключения тела, слова отказа операции договора)."""
    with pytest.raises(ServiceError) as old:
        body_call()
    with pytest.raises(ApiError) as new:
        contract_call()
    return _former(old.value), _said(op, new.value)


def test_the_fleet_and_the_limit_say_the_former_words(st):
    st.w.fleet_running = True
    old, new = _both(st, "slots.join_peek", st.join.peek_slot, st.join.join_peek)
    assert new == old
    old, new = _both(st, "slots.join_issue", st.join.issue,
                     lambda: st.join.join_issue("new", None, None, m.BotChoice(token=None)))
    assert new == old
    st.w.fleet_running = False
    st.conf = dataclasses.replace(st.conf, link_ports=[443])                 # порта второму слоту нет — с разметкой
    st.slot(1)
    old, new = _both(st, "slots.join_peek", st.join.peek_slot, st.join.join_peek)
    assert new == old and "<code>" in new[0] and "<code>" not in new[1]
    for n in (2, 3):
        st.slot(n)
    old, new = _both(st, "slots.join_peek", st.join.peek_slot, st.join.join_peek)
    assert new == old


def test_a_device_and_no_admin_say_the_former_words(st):
    dev = st.admin_device("Чужое")
    dev.client_id = 7
    old, new = _both(st, "slots.join_issue", lambda: st.join.issue(device_id=dev.id),
                     lambda: st.join.join_issue("new", None, dev.id, m.BotChoice(token=None)))
    assert new == old
    st.w.admin = None
    old, new = _both(st, "slots.join_issue", st.join.issue,
                     lambda: st.join.join_issue("new", None, None, m.BotChoice(token=None)))
    assert new == old


def test_a_slot_that_is_not_there_says_gone(st):
    old, new = _both(st, "slots.join_issue", lambda: st.join.issue(slot_id=2),
                     lambda: st.join.join_issue("replace", 2, None, m.BotChoice(token=None)))
    assert new == old
    with pytest.raises(ApiError) as e:
        st.join.join_issue("replace", None, None, m.BotChoice(token=None))
    assert _said("slots.join_issue", e.value) == old, "вид заявки без слота — те же слова"


def test_a_refused_firewall_says_the_whole_former_sentence(st):
    st.w.fw_refuse = "DUMMY: nft занят"
    old, new = _both(st, "slots.join_issue", st.join.issue,
                     lambda: st.join.join_issue("new", None, None, m.BotChoice(token=None)))
    assert new == old and "DUMMY: nft занят" in new[1] and new[1] != "DUMMY: nft занят"


def test_a_failure_after_the_code_says_the_former_words(st, monkeypatch):
    got = st.join.join_issue("new", None, None, m.BotChoice(token=None))

    def boom(slot, join, text):
        raise ServiceError("Устройство слота не найдено")
    monkeypatch.setattr(st.join, "code", boom)
    with pytest.raises(ApiError) as e:
        st.join.join_code(got.slot, got.join, "K7F2QX")
    assert _said("slots.join_code", e.value) == _former(ServiceError("Устройство слота не найдено"))


def test_a_join_token_of_the_wrong_form_says_the_record_words(tmp_path):
    from tests.slotslinkstand import Stand as LinkStand
    ls = LinkStand(tmp_path / "link.db")
    try:
        with pytest.raises(ApiError) as e:
            ls.token.join_bot_put(2, "not-a-token-not-a-token")
        assert _said("slots.join_bot_put", e.value) == _former(ServiceError("DUMMY"))
    finally:
        ls.close()
