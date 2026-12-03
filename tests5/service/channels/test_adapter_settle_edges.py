"""Итог положенного токена на краях: обрыв между записями итога, «не узнать» юнита подряд, сверка на старте, отказ
остановки юнита службой хоста.

Цена ошибки: обрыв между записями оставляет «включён» при снятом юните без повтора; строка журнала каждым тактом
монитора; агент, остановленный между ответом службы хоста и записью «выключен», навсегда показывает «включён»;
первый токен, отвергнутый Telegram и не остановленный службой хоста, выдан за «прежний вернулся» — «включён, номер 0»,
а юнит крутит отвергнутый токен.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.build import RECONCILE
from awgbot.agent.channels.telegram.store import LINK, Store
from awgbot.core.unit.model import UnitState
from tests5.kit import plugged

from . import _make
from ._make import Absent, BOT_ID, TOKEN
from .test_adapter_lay import OLD_ID, _stand, bot, hello, info, settles
from .test_adapter_lay_host import Stopped, _laid_over_old
from .test_adapter_settled_before import OFF, ON, UNKNOWN, _stopped_after_the_host_answer

STRANGE = UnitState("active", "", "success")         # systemd ответил, слово о файле юнита — вне перечня


@pytest.fixture
def host():
    return _make.bot_host()


def _first_lay(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    return st


def _rebuilt(st, host, ui=None):
    """Новый процесс агента над той же базой (сборка целиком: нужен шаг старта)."""
    from awgbot.agent.channels.telegram import build as telegram_build
    from awgbot.agent.channels.telegram._host import core as telegram_host
    place = plugged(Absent(telegram_api.Ui), ui)
    return telegram_build.build(st.base, host=telegram_host.Core(host), ui=place, monotonic=st.clock.monotonic)


def _start(built) -> None:
    next(s for s in built.starts if s.name == RECONCILE).run()


def _unit(host, state) -> None:
    host.reset("unit.state")
    host.answer("unit.state", state)


# ── обрыв между записями итога ───────────────────────────────────────────────

@pytest.mark.parametrize("over_old", [False, True], ids=["first-token", "over-old"])
def test_a_stop_between_the_records_of_the_verdict_repeats_it(tmp_path, host, monkeypatch, over_old):
    st = _laid_over_old(tmp_path, host) if over_old else _first_lay(tmp_path, host)
    real = Store.put
    after: list[int] = []

    def put(self, key, value):
        if after:
            after.append(1)
            if len(after) == 3:                     # вторая запись после ответа службы хоста
                after.clear()
                raise Stopped
        return real(self, key, value)
    monkeypatch.setattr(Store, "put", put)

    def settle(adapter: str, accepted: bool) -> str:
        after.append(0)
        return "restored" if over_old else "off"
    host.reset("unit.adapter_settle")
    host.answer_with("unit.adapter_settle", settle)
    with pytest.raises(Stopped):
        hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    assert Store(st.kernel).get(LINK).get("wait") == BOT_ID, "отметка повтора снята раньше записи адаптера"
    host.reset("unit.adapter_settle")
    host.answer("unit.adapter_settle", "idle")
    _unit(host, ON if over_old else OFF)
    again = _rebuilt(st, host, bot(info(OLD_ID)))
    _start(again)
    if over_old:
        again.api.adapter_up()                      # привет вернувшегося прежнего бота
    now = again.api.adapter()
    want = (True, False, True) if over_old else (False, False, True)
    assert (now.on, now.waiting, now.refused) == want, now
    assert settles(host)[-2:] == [False, False], "итог не повторён"


# ── «не узнать» юнита подряд ─────────────────────────────────────────────────

def test_an_unknown_unit_state_is_said_once_per_run_of_failures(tmp_path, host, caplog):
    st = _first_lay(tmp_path, host)
    _stopped_after_the_host_answer(st, host)
    _unit(host, UNKNOWN)
    again = _rebuilt(st, host, bot(info(BOT_ID))).api
    caplog.set_level(logging.WARNING, logger="awgbot.agent.telegram")
    for _ in range(3):
        again.adapter_up()
    said = [r for r in caplog.records if r.name == "awgbot.agent.telegram" and r.levelno >= logging.WARNING]
    assert len(said) == 1, [r.getMessage() for r in said]
    _unit(host, STRANGE)
    again.adapter_up()
    again.adapter_up()
    said = [r for r in caplog.records if r.name == "awgbot.agent.telegram" and r.levelno >= logging.WARNING]
    assert len(said) == 2 and said[0].args != said[1].args, "иная причина не названа отдельно"
    assert again.adapter().waiting
    _unit(host, OFF)
    again.adapter_up()
    assert again.adapter().waiting is False


# ── сверка на старте ─────────────────────────────────────────────────────────

def _on_server(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(BOT_ID)))
    st.api.adapter_up()
    assert st.api.adapter().on
    return st


def test_a_start_with_the_unit_switched_off_records_the_adapter_off(tmp_path, host):
    st = _on_server(tmp_path, host)
    _unit(host, OFF)
    assert RECONCILE in st.start(after_listen=False)
    assert st.api.adapter().on is False
    assert len(host.calls_of("unit.state")) == 1


@pytest.mark.parametrize("state", ["unknown", "strange", "refused", "on"])
def test_a_start_that_cannot_tell_or_sees_the_unit_on_changes_nothing(tmp_path, host, state):
    st = _on_server(tmp_path, host)
    if state == "refused":
        host.reset("unit.state")
        host.refuse("unit.state", "unavailable")
    else:
        _unit(host, {"unknown": UNKNOWN, "strange": STRANGE, "on": ON}[state])
    st.start(after_listen=False)
    now = st.api.adapter()
    assert (now.on, now.number) == (True, BOT_ID), now


def test_a_start_with_the_adapter_off_does_not_ask_the_unit(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=host)
    st.start(after_listen=False)
    assert host.calls_of("unit.state") == []


# ── служба хоста не остановила юнит ──────────────────────────────────────────

def test_a_first_token_whose_unit_did_not_stop_is_not_the_previous_bot_back(tmp_path, host):
    st = _first_lay(tmp_path, host)
    host.reset("unit.adapter_settle")
    host.refuse("unit.adapter_settle", "failed", why="stop")
    _unit(host, ON)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    now = st.api.adapter()
    assert (now.on, now.number) != (True, 0), now
    assert (now.waiting, now.refused) == (True, True), "отметка повтора снята без итога службы хоста"
    host.reset("unit.adapter_settle")
    host.answer("unit.adapter_settle", "off")
    ui = bot(info(BOT_ID, ok=False, why="refused"))
    hello(st, ui)
    now = st.api.adapter()
    assert (now.on, now.waiting, now.refused) == (False, False, True), now
    assert settles(host) == [False, False]
    assert ui.ops() == [], "о вынесенном итоге снова спрошен бот"


def test_a_unit_not_stopped_but_switched_off_records_off_and_the_start_repeats_the_verdict(tmp_path, host):
    st = _first_lay(tmp_path, host)
    host.reset("unit.adapter_settle")
    host.refuse("unit.adapter_settle", "failed", why="stop")
    _unit(host, OFF)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    assert st.api.adapter().on is False
    assert Store(st.kernel).get(LINK).get("wait") == BOT_ID
    host.reset("unit.adapter_settle")
    host.answer("unit.adapter_settle", "off")
    again = _rebuilt(st, host)
    _start(again)
    now = again.api.adapter()
    assert (now.on, now.waiting, now.refused) == (False, False, True), now
    assert "wait" not in Store(st.kernel).get(LINK)
    assert settles(host) == [False, False]


def test_a_stop_refused_over_the_previous_bot_keeps_the_mark_until_the_repeat(tmp_path, host):
    st = _laid_over_old(tmp_path, host)
    host.reset("unit.adapter_settle")
    host.refuse("unit.adapter_settle", "failed", why="stop")
    _unit(host, ON)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    assert st.api.adapter().waiting, "итог, не доведённый службой хоста, выдан за вынесенный"
    host.reset("unit.adapter_settle")
    host.answer("unit.adapter_settle", "idle")
    hello(st, bot(info(OLD_ID)))
    now = st.api.adapter()
    assert (now.on, now.number, now.waiting, now.refused) == (True, 0, False, True), now
    hello(st, bot(info(OLD_ID)))
    assert st.api.adapter().number == OLD_ID
    assert settles(host) == [True, False, False]
