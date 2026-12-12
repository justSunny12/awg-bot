"""Токен бота, введённый к заявке сопряжения (`join_bot_put`): секрет заявки номера до верного кода, перенос в секрет
слота после его коммита, «бот занят» по заявкам других номеров, хвосты секретов, отказ файла секретов.

Цена ошибки: отменённая замена оставляет слот с токеном, которого на шлюзе нет (карточка, отпечаток и «бот занят»
о нём); обрыв между кодом и переносом увозит шлюзу не тот токен или не довозит никакого; один бот в заявках двух
номеров — два агента перехватывают обновления друг у друга; такт хвостов снимает токен под принятый код; сбой
файла секретов в коде сжигает попытку и оставляет устройство-сироту.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.slots.cfg import desired
from awgbot.agent.wire.gwchan import doc
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Hidden

from .._make import TOKEN, why
from ._make import GW_ME, JOIN_TTL_S, OTHER_BOT_TOKEN, SAME_BOT_TOKEN, Session, code_for, first_of, three_slots

NEW_ME = BotIdentity(id=1234567892, username="gw_new_bot", name="Gw new")   # бот токена `OTHER_BOT_TOKEN`
SLOT_1, JOIN_1 = "GW_BOT_TOKEN_1", "GW_JOIN_BOT_TOKEN_1"


def _ctx(w):
    return w.built.api._ctx


def _bot_section(w, n):
    ctx = _ctx(w)
    with ctx.store.snapshot():
        return desired.want(ctx, ctx.store.rows.get(int(n))).sections.get("bot")


def _memo(w, n):
    ctx = _ctx(w)
    with ctx.store.snapshot():
        return ctx.store.state.obj("gw_bot_me", int(n))


def _code(w, j):
    gw = w.gws[j.slot]
    eph = first_of(Session(w, gw, j.slot).send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        return w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))


def _replace_with_new_token(w):
    """Слот 1 на боте `TOKEN` (введён на сервере, имя известно); замена устройства с новым токеном."""
    w.slot(1)
    with w.acts():
        w.slots.bot_put(1, TOKEN, GW_ME)
    j = w.issue(kind="replace", slot=1).join
    with w.acts():
        w.slots.join_bot_put(1, OTHER_BOT_TOKEN, NEW_ME)
    return j


def _refuse(monkeypatch, w, op, name=None):
    """Файл секретов модуля отказывает операцией `op` (`get` — любое чтение, и всех записей разом; `put`) — по
    всем именам или по одному."""
    secrets = _ctx(w).secrets
    real = getattr(secrets, op)

    def broken(key, *a):
        if name is None or key == name:
            raise OSError(5, "DUMMY input/output error")
        return real(key, *a)
    monkeypatch.setattr(secrets, op, broken)
    if op == "get" and name is None:
        monkeypatch.setattr(secrets, "items", lambda: broken(None))


# ── замена с новым токеном ───────────────────────────────────────────────────

def test_a_cancelled_replace_leaves_the_slot_on_its_bot(w):
    j = _replace_with_new_token(w)
    before, memo = w.slots.bot(1), _memo(w, 1)
    assert w.slots.bot(1) == before
    with w.acts():
        w.slots.join_cancel(1, j.id)
    assert w.secrets().get(SLOT_1) == TOKEN, "секрет слота заменён токеном отменённой заявки"
    assert w.slots.bot(1) == before, "карточка бота слота (отпечаток, имя) — о токене заявки"
    assert _memo(w, 1) == memo, "память о боте слота переписана до кода"
    assert _bot_section(w, 1) == doc.BotSec(p="telegram", token=TOKEN), "прежнему шлюзу едет токен заявки"


def test_a_right_code_of_a_replace_takes_the_new_token(w):
    j = _replace_with_new_token(w)
    assert _code(w, j).result == "ok"
    assert w.secrets().get(SLOT_1) == OTHER_BOT_TOKEN, "токен заявки не стал токеном слота"
    assert w.secrets().get(JOIN_1) is None, "секрет заявки пережил перенос"
    assert _bot_section(w, 1) == doc.BotSec(p="telegram", token=OTHER_BOT_TOKEN)
    who = w.slots.bot(1).identity
    assert who is not None and who.handle == NEW_ME.username, "память о боте токена заявки не перешла слоту"


def test_a_break_between_the_code_and_the_carry_sends_no_bot_and_the_start_finishes_it(w, monkeypatch):
    j = _replace_with_new_token(w)
    _refuse(monkeypatch, w, "put", SLOT_1)
    assert _code(w, j).result == "ok", "отказ переноса после коммита кода сорвал сам код"
    assert w.secrets().get(SLOT_1) == TOKEN
    assert _bot_section(w, 1) is None, "раздел `bot` до переноса: шлюзу уехал бы прежний токен под новой отметкой"
    w.clock.shift(seconds=JOIN_TTL_S + 60)               # отметка ввода истекла: держит только принятый код
    w.tick("slots.links")
    assert w.secrets().get(JOIN_1) == OTHER_BOT_TOKEN, "такт хвостов снял токен, который ждёт переноса"
    w2 = w.restart()
    assert w2.secrets().get(SLOT_1) == OTHER_BOT_TOKEN, "шаг старта не довёл перенос"
    assert w2.secrets().get(JOIN_1) is None
    assert _bot_section(w2, 1) == doc.BotSec(p="telegram", token=OTHER_BOT_TOKEN)


def test_a_token_put_before_the_command_brings_its_bot_name_to_the_slot(make):
    w = make(settings=three_slots())
    w.slot(1)
    with w.acts():
        w.slots.join_bot_put(2, TOKEN, GW_ME)
    assert w.slots.bot(2).token is False, "токен заявки виден как токен номера до кода"
    assert w.secrets().get("GW_BOT_TOKEN_2") is None
    j = w.issue().join
    assert j.slot == 2 and _code(w, j).result == "ok"
    assert w.slots.bot(2).identity == m.BotIdent(provider="telegram", handle=GW_ME.username, name=GW_ME.name)


# ── «бот занят» ──────────────────────────────────────────────────────────────

def test_the_same_bot_in_joins_of_two_numbers_is_taken(make):
    w = make(settings=three_slots())
    w.slot(1)
    with w.acts():
        w.slots.join_bot_put(2, TOKEN)
    for op, n in (("join_bot_put", 3), ("bot_put", 1)):
        with w.acts(), pytest.raises(ApiError) as e:
            getattr(w.slots, op)(n, SAME_BOT_TOKEN)
        assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "taken", op
    with w.acts():
        w.slots.join_bot_put(2, SAME_BOT_TOKEN)          # свой номер — не «другой шлюз»
    assert w.secrets().get("GW_JOIN_BOT_TOKEN_2") == SAME_BOT_TOKEN


# ── хвосты секретов ──────────────────────────────────────────────────────────

def test_a_join_token_older_than_its_term_goes_and_the_slot_token_stays(w):
    w.slot(1)
    w.token_put(1)
    j = w.issue(kind="replace", slot=1).join
    with w.acts():
        w.slots.join_bot_put(1, OTHER_BOT_TOKEN)
        w.slots.join_cancel(1, j.id)
    w.tick("slots.links")
    assert w.secrets().get(JOIN_1) == OTHER_BOT_TOKEN, "отметка в сроке, а секрет заявки снят"
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.links")
    assert w.secrets().get(JOIN_1) is None, "секрет заявки пережил срок отметки"
    assert w.secrets().get(SLOT_1) == TOKEN, "такт снял секрет слота"


def test_an_open_join_holds_its_token_past_the_term_of_the_input(make):
    """Токен введён задолго до команды: срок отметки от ввода вышел, а заявка ещё идёт — секрет держит она."""
    w = make(settings=three_slots())
    w.slot(1)
    with w.acts():
        w.slots.join_bot_put(2, TOKEN)
    w.clock.shift(seconds=JOIN_TTL_S - 600)
    j = w.issue().join
    w.clock.shift(seconds=1200)
    w.tick("slots.links")
    assert w.slots.join(2) is not None and w.slots.join(2).state == "waiting", "заявка закрылась (тест не про то)"
    assert w.secrets().get("GW_JOIN_BOT_TOKEN_2") == TOKEN, "такт снял токен идущей заявки"
    assert j.slot == 2


def test_a_slot_token_without_a_row_is_a_tail_even_under_an_open_join(make):
    w = make(settings=three_slots())
    w.slot(1)
    j = w.issue().join
    w.token_put(j.slot)
    w.tick("slots.links")
    assert w.secrets().get(f"GW_BOT_TOKEN_{j.slot}") is None, "секрет слота без строки пережил такт хвостов"
    assert w.slots.join(j.slot) is not None


# ── отказ файла секретов ─────────────────────────────────────────────────────

def test_an_unreadable_secret_file_refuses_the_code_without_spending_it(w, monkeypatch):
    j = w.issue().join
    with w.acts():
        w.slots.join_bot_put(1, TOKEN, GW_ME)
    gw = w.gws[1]
    eph = first_of(Session(w, gw, 1).send(gw.join_hello(j.id)), "join_eph")
    before = list(w.devices.all())
    with monkeypatch.context() as mp:
        _refuse(mp, w, "get")
        with w.acts(), pytest.raises(ApiError) as e:
            w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "refused"
    assert (w.slots.join(1).state, w.slots.join(1).left) == ("connected", m.JOIN_TRIES), "попытка потрачена"
    assert list(w.devices.all()) == before, "код без принятия завёл устройство"
    assert w.slots.list() == []
    with w.acts():
        assert w.slots.join_code(1, j.id, code_for(gw, eph, j.id)).result == "ok"


@pytest.mark.parametrize("op", ["join_bot_put", "bot_put"])
def test_an_unreadable_secret_file_refuses_a_token_by_contract(w, monkeypatch, op):
    w.slot(1)
    w.slot(2)
    _refuse(monkeypatch, w, "get")
    with w.acts(), pytest.raises(ApiError) as e:
        getattr(w.slots, op)(1, TOKEN)
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "refused"


# ── договор ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("op", ["join_bot_put", "bot_put"])
def test_the_token_is_hidden_on_the_way_in(op):
    hints = typing.get_type_hints(getattr(slots_api.Api, op), include_extras=True)
    assert any(isinstance(x, Hidden) for x in getattr(hints["token"], "__metadata__", ())), \
        f"slots.{op}: токен не помечен секретом на входе"


# ── команда заново ───────────────────────────────────────────────────────────

def test_a_command_given_again_keeps_the_token_put_to_its_join(w):
    """Токен введён к заявке, команду выдали ещё раз (шлюз не выполнил первую): верный код везёт введённый токен,
    а не прежний токен слота — последний ввод побеждает."""
    w.slot(1)
    with w.acts():
        w.slots.bot_put(1, TOKEN, GW_ME)
    w.issue(kind="replace", slot=1)
    with w.acts():
        w.slots.join_bot_put(1, OTHER_BOT_TOKEN, NEW_ME)
    j = w.issue(kind="replace", slot=1).join
    assert j.bot_token is True, "отметка ввода не перешла к новой заявке"
    assert _code(w, j).result == "ok"
    assert w.secrets().get(SLOT_1) == OTHER_BOT_TOKEN, "после повторной команды уехал прежний токен слота"


def test_a_command_given_again_without_a_slot_token_is_still_accepted_by_the_code(w):
    """Слот без токена (перенос без него): токен к заявке, команда дважды — код принимается (выдача не обещала
    того, в чём код отказал бы)."""
    w.slot(1)
    assert w.secrets().get(SLOT_1) is None
    w.issue(kind="replace", slot=1)
    j = w.issue(kind="replace", slot=1).join
    assert _code(w, j).result == "ok"
