"""Бот шлюза (`bot`, `bot_put`, `bot_off`, `token_slots`; правило 46, правило 27): токен меняется только на
сервере, хранится секретом `GW_BOT_TOKEN_<N>`, бот сервера и бот другого шлюза не годятся, новый токен снимает
«без бота», кто бот — по ответу мессенджера.

Цена ошибки: шлюз получает токен бота сервера — два процесса на одном боте, бот сервера замолкает; один бот
достаётся двум шлюзам; токен оказывается в данных отказа (в чате и журнале); «без бота» остаётся после нового
токена — шлюз молчит; «нет данных» о боте показан как «бота нет».
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError

from .._make import TOKEN, TOKEN_2, why
from ..join._make import GW_ME, GW_ME_2, OTHER_BOT_TOKEN, SAME_BOT_TOKEN, SERVER_BOT_TOKEN, secrets_in


def _put(w, n, token, me=None):
    with w.acts():
        return w.slots.bot_put(n, token, me)


# ── чтение ───────────────────────────────────────────────────────────────────

def test_a_number_without_a_row_has_an_empty_bot(w):
    assert w.slots.bot(3) == m.Bot(slot=3, token=False, off=False, identity=None)


def test_a_slot_without_a_token_has_no_bot_but_is_not_botless(w):
    """«Нет данных» не превращается в «бота нет» (правило 27)."""
    w.slot(1)
    assert w.slots.bot(1) == m.Bot(slot=1, token=False, off=False, identity=None)
    assert w.slots.channel(1).no_bot is False


# ── новый токен ──────────────────────────────────────────────────────────────

def test_a_token_is_kept_as_the_secret_of_the_slot(w):
    w.slot(1)
    got = _put(w, 1, TOKEN, GW_ME)
    assert got == m.BotPut(new_bot=False, online=False), "первый токен — «новый бот» или шлюз «на связи»"
    assert w.secrets().get("GW_BOT_TOKEN_1") == TOKEN
    bot = w.slots.bot(1)
    assert (bot.token, bot.off) == (True, False)
    assert bot.identity == m.BotIdent(provider="telegram", handle=GW_ME.username, name=GW_ME.name)


def test_a_token_of_another_bot_is_a_new_bot(w):
    w.slot(1)
    _put(w, 1, TOKEN, GW_ME)
    assert _put(w, 1, TOKEN_2, GW_ME_2).new_bot is True
    assert w.secrets().get("GW_BOT_TOKEN_1") == TOKEN_2


def test_a_new_token_of_the_same_bot_is_not_a_new_bot(w):
    w.slot(1)
    _put(w, 1, TOKEN, GW_ME)
    assert _put(w, 1, SAME_BOT_TOKEN, GW_ME).new_bot is False


def test_a_new_token_lifts_no_bot(w):
    w.slot(1)
    with w.acts():
        w.slots.bot_off(1)
    _put(w, 1, TOKEN, GW_ME)
    assert w.slots.bot(1).off is False, "«без бота» осталось после нового токена"
    assert w.slots.channel(1).no_bot is False


def test_tokens_of_two_slots_live_apart(w):
    w.slot(1)
    w.slot(2)
    _put(w, 1, TOKEN, GW_ME)
    _put(w, 2, TOKEN_2, GW_ME_2)
    assert (w.secrets().get("GW_BOT_TOKEN_1"), w.secrets().get("GW_BOT_TOKEN_2")) == (TOKEN, TOKEN_2)
    assert w.slots.bot(2).identity.handle == GW_ME_2.username


# ── отказы ───────────────────────────────────────────────────────────────────

def _refused(w, n, token, me=None):
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.bot_put(n, token, me)
    assert secrets_in(e.value.data, token) == [], "токен — в данных отказа"
    return e


def test_a_token_not_of_the_form_is_refused(w):
    w.slot(1)
    e = _refused(w, 1, "DUMMY-not-a-token-at-all")
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "form"
    assert w.slots.bot(1).token is False


def test_the_server_bot_is_refused(w):
    w.slot(1)
    e = _refused(w, 1, SERVER_BOT_TOKEN)
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "server"
    assert w.secrets().get("GW_BOT_TOKEN_1") is None


def test_a_bot_of_another_gateway_is_refused(w):
    w.slot(1)
    w.slot(2)
    _put(w, 2, TOKEN, GW_ME)
    e = _refused(w, 1, SAME_BOT_TOKEN)
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "taken"
    assert w.secrets().get("GW_BOT_TOKEN_1") is None


def test_the_own_slot_is_not_another_gateway(w):
    w.slot(1)
    w.slot(2)
    _put(w, 1, TOKEN, GW_ME)
    assert _put(w, 1, TOKEN, GW_ME).new_bot is False


def test_a_messenger_answer_naming_another_bot_is_refused(w):
    """`me` назвал не того бота, чей номер в токене, — отказ до любых сверок."""
    w.slot(1)
    e = _refused(w, 1, OTHER_BOT_TOKEN, GW_ME)
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "refused"


def test_a_token_without_an_answer_is_checked_by_its_number(w):
    """Без `me` бот сверяется по номеру в токене: номер бота сервера — отказ."""
    w.slot(1)
    e = _refused(w, 1, SERVER_BOT_TOKEN, None)
    assert e.value.data.get("bot") == "server"
    assert _put(w, 1, TOKEN).online is False


# ── «без бота» ───────────────────────────────────────────────────────────────

def test_no_bot_is_written_and_answers_offline(w):
    w.slot(1)
    _put(w, 1, TOKEN, GW_ME)
    with w.acts():
        assert w.slots.bot_off(1) is False, "шлюз не на связи назван «на связи»"
    assert w.slots.bot(1).off is True
    assert w.slots.channel(1).no_bot is True, "решение «без бота» не видно в канале"


def test_no_bot_twice_is_the_same(w):
    w.slot(1)
    with w.acts():
        w.slots.bot_off(1)
        w.slots.bot_off(1)
    assert w.slots.bot(1).off is True


def test_no_bot_of_a_missing_slot(w):
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.bot_off(3)
    assert why(e) == ("failed", m.NO_SLOT)


# ── перечень для нового токена ───────────────────────────────────────────────

def test_token_slots_name_the_usable_slots(w):
    w.slot(1)
    w.slot(2)
    assert sorted(w.slots.token_slots()) == [1, 2]


def test_no_slots_no_token_slots(w):
    assert w.slots.token_slots() == []


def test_bot_actions_tell_nothing(w):
    """Токен и «без бота» — решения администратора: событий о них слоты не выпускают."""
    w.slot(1)
    _put(w, 1, TOKEN, GW_ME)
    with w.acts():
        w.slots.bot_off(1)
    assert w.events("slots").kinds() == []


# ── отпечаток токена ─────────────────────────────────────────────────────────

def test_the_bot_names_the_print_of_its_token_not_the_token(w):
    """`Bot.token_print` — отпечаток токена (`prints.section_print("token", …)`), по нему соседи сверяют, сменился ли
    токен; самого токена в чтении нет; токена нет — пусто."""
    from awgbot.agent.wire.gwchan import prints
    w.slot(1)
    assert w.slots.bot(1).token_print == ""
    _put(w, 1, TOKEN, GW_ME)
    got = w.slots.bot(1)
    assert got.token_print == prints.section_print("token", TOKEN) and TOKEN not in repr(got)
    _put(w, 1, SAME_BOT_TOKEN, GW_ME)
    assert w.slots.bot(1).token_print == prints.section_print("token", SAME_BOT_TOKEN), "смена токена не видна"
    with w.acts():
        w.slots.bot_off(1)
    assert w.slots.bot(1).token_print == ""
