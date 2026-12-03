"""Бот шлюза при верном коде сопряжения: токен у номера (записан до команды или стоял) — отметка «введён», шлюзу
его повезёт документ; токена нет — ничего: шлюз подключается и ждёт токен, который повезёт `bot_put`.

Цена ошибки: токен, введённый при подключении, снят кодом — шлюз встаёт без бота, хотя администратор его дал;
отметки нет — токен лежит в секретах, а шлюзу не едет никогда; у слота без токена записано выключение бота —
следующий токен не дошёл бы.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots.cfg import desired
from awgbot.agent.wire.gwchan import doc

from .._make import TOKEN
from ._make import GW_ME, accepted


def _ctx(w):
    return w.built.api._ctx


def _bot_section(w, n):
    ctx = _ctx(w)
    with ctx.store.snapshot():
        return desired.want(ctx, ctx.store.rows.get(int(n))).sections.get("bot")


def test_a_command_without_a_token_leaves_the_gateway_waiting_for_one(w):
    j = accepted(w)
    assert w.slots.bot(j.slot).token is False
    assert not _ctx(w).store.state.text("gw_token_push", int(j.slot)), "отметка «введён» без токена"
    assert _bot_section(w, j.slot) is None, "документ слота без токена несёт раздел бота"
    with w.acts():
        w.slots.bot_put(j.slot, TOKEN, GW_ME)
    assert _bot_section(w, j.slot) == doc.BotSec(p="telegram", token=TOKEN), "токен после кода шлюзу не едет"


def test_a_token_put_to_the_number_before_the_command_goes_after_the_code(w):
    if w.users.admin() is None:
        w.admin()
    n = w.slots.join_peek()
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
