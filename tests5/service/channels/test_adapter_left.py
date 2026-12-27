"""Итог смены токена, который никто не ждёт: агент убит между постановкой токена и итогом либо служба хоста итог не взяла.

Цена ошибки: отложенный прежний файл лежит бессрочно, и отказ следующей смены ставит на место его, давно отозванный,
а не рабочий: бот без связи, управление — только из терминала.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram.build import ASK_JOB
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused

from . import _make
from ._make import BOT_ID, OLD_TOKEN, TOKEN
from .test_adapter import OLD_ID, bot, info


class Killed(BaseException):
    """Процесс агента убит: ни отказа, ни итога."""


def _killed_in_the_wait(tmp_path, *answers):
    """Работает прежний бот; смена на `TOKEN` дошла до службы хоста, и агент убит. Новый агент — над той же базой."""
    h = _make.bot_host()
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(OLD_ID), *answers))
    st.api.adapter_put(OLD_TOKEN)
    hello = h.restarted[:]                                # type: ignore[attr-defined]

    def die() -> None:
        raise Killed
    h.restarted[:] = [die]                                # type: ignore[attr-defined]
    with pytest.raises(Killed):
        st.api.adapter_put(TOKEN)
    h.restarted[:] = hello                                # type: ignore[attr-defined]
    return st, h


def _settled(h) -> list[bool]:
    return [bool(c["accepted"]) for c in h.calls_of("unit.adapter_settle")][1:]      # первый — итог прежней смены


def test_the_new_bot_naming_itself_settles_the_change_once(tmp_path):
    st, h = _killed_in_the_wait(tmp_path, info(BOT_ID))
    st.api.adapter_up()
    st.api.adapter_up()
    assert _settled(h) == [True] and st.api.adapter().number == BOT_ID


def test_a_token_refused_by_telegram_returns_the_previous_one(tmp_path):
    st, h = _killed_in_the_wait(tmp_path, info(BOT_ID, ok=False, why="refused"))
    st.api.adapter_up()
    assert _settled(h) == [False]
    assert h.file == [OLD_TOKEN.encode()]                 # type: ignore[attr-defined]


def test_an_unchecked_token_waits_for_the_next_answer(tmp_path):
    st, h = _killed_in_the_wait(tmp_path, info(OLD_ID), info(BOT_ID, ok=False, why="unreachable"), info(BOT_ID))
    st.api.adapter_up()
    st.api.adapter_up()
    assert _settled(h) == [], "прежний бот или молчащий Telegram сошли за итог"
    st.tick(ASK_JOB)
    assert _settled(h) == [True]


def test_an_outcome_the_host_did_not_take_is_named_again(tmp_path):
    st, h = _killed_in_the_wait(tmp_path, info(BOT_ID))
    h.reset("unit.adapter_settle")
    h.answer_with("unit.adapter_settle", lambda adapter, accepted: (_ for _ in ()).throw(
        HostRefused(HostRefusal(op="unit.adapter_settle", code="busy", why="lock"))))
    st.api.adapter_up()                                   # отказ службы хоста не роняет привет бота
    h.reset("unit.adapter_settle")
    h.answer_with("unit.adapter_settle", lambda adapter, accepted: "kept")
    before = len(h.calls_of("unit.adapter_settle"))
    st.api.adapter_up()
    assert h.calls_of("unit.adapter_settle")[before:] == [{"adapter": "telegram", "accepted": True}]


def test_switching_off_forgets_the_change(tmp_path):
    st, h = _killed_in_the_wait(tmp_path, info(BOT_ID))
    h.answer("unit.adapter_off", True)
    st.api.adapter_off()
    st.api.adapter_up()
    assert _settled(h) == []
