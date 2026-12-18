"""Бот шлюза при верном коде сопряжения: токен у номера (записан до команды или стоял) — отметка «введён», шлюзу
его повезёт документ; токена нет — ни команды, ни кода: шлюз без бота не подключается (порядок 4.2.0 — токен,
команда, код).

Цена ошибки: токен, введённый при подключении, снят кодом — шлюз встаёт без бота, хотя администратор его дал;
отметки нет — токен лежит в секретах, а шлюзу не едет никогда; команда или код без токена — шлюз без бота, ответить
на его вопросы негде; отказ кода тратит попытку или оставляет устройство.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots.cfg import desired
from awgbot.agent.wire.gwchan import doc

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError

from .._make import TOKEN, link_name, why
from ._make import GW_ME, Session, accepted, code_for, first_of, link_steps


def _ctx(w):
    return w.built.api._ctx


def _bot_section(w, n):
    ctx = _ctx(w)
    with ctx.store.snapshot():
        return desired.want(ctx, ctx.store.rows.get(int(n))).sections.get("bot")


def test_a_command_without_a_token_is_refused_before_the_link(w):
    w.admin()
    n = w.slots.join_peek().slot
    w.prepare(n)
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_issue("new", None, None)
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "absent"
    assert link_steps(w, link_name(n)) == [], "линк поставлен под команду без токена"
    assert w.slots.joins() == [] and w.slots.join_peek().slot == n, "отказ занял номер"
    w.bot_ready(n)
    with w.acts():
        assert w.slots.join_issue("new", None, None).join.slot == n


def test_a_code_without_a_token_is_refused_and_spends_no_try(w):
    j = w.issue().join
    gw = w.gws[j.slot]
    eph = first_of(Session(w, gw, j.slot).send(gw.join_hello(j.id)), "join_eph")
    assert w.secrets().drop(f"GW_JOIN_BOT_TOKEN_{j.slot}"), "у заявки не было токена (тест не про то)"
    before = list(w.devices.all())
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "absent"
    got = w.slots.join(j.slot)
    assert got is not None and (got.state, got.left) == ("connected", m.JOIN_TRIES), "попытка потрачена"
    assert list(w.devices.all()) == before, "код без токена завёл устройство"
    assert w.slots.list() == []
    with w.acts():
        w.slots.join_bot_put(j.slot, TOKEN, GW_ME)
        assert w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id)).result == "ok"
    assert _bot_section(w, j.slot) == doc.BotSec(p="telegram", token=TOKEN)


def test_a_token_put_to_the_number_before_the_command_goes_after_the_code(w):
    if w.users.admin() is None:
        w.admin()
    n = w.slots.join_peek().slot
    with w.acts():
        w.slots.join_bot_put(n, TOKEN, GW_ME)
    j = accepted(w)
    assert j.slot == n
    assert w.secrets().get(f"GW_BOT_TOKEN_{n}") == TOKEN, "токен, введённый до команды, снят кодом"
    assert _ctx(w).store.state.text("gw_token_push", int(n)), "отметки «введён» нет"
    assert _bot_section(w, n) == doc.BotSec(p="telegram", token=TOKEN)


@pytest.mark.parametrize("kind", ["replace", "same"])
def test_a_token_standing_at_the_slot_goes_after_the_code_of_a_rejoin(w, kind):
    """Токен лежит у слота без отметки «введён» (так его раскладывает перенос) — повторное подключение в тот же
    слот ставит отметку: шлюзу его везёт документ."""
    w.slot(1)
    w.token_put(1)
    assert not _ctx(w).store.state.text("gw_token_push", 1), "отметка до кода (тест не про то)"
    assert _bot_section(w, 1) is None
    accepted(w, kind=kind, slot=1)
    assert _ctx(w).store.state.text("gw_token_push", 1), "отметки «введён» нет"
    assert _bot_section(w, 1) == doc.BotSec(p="telegram", token=TOKEN)
