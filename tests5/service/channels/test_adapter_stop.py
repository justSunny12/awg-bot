"""Адаптер Telegram: остановка процесса будит ожидание смены токена; отказ включения по лежащему токену
называет итог службе хоста.

Цена ошибки: смена токена в полёте держит остановку агента до минуты (и выход — до SIGKILL); «оставить токен —
да», бот не назвал себя — установка не закончена, а юнит бота на автозагрузке и перезапускается без конца.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.core.unit.model import AdapterPut
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost, fake

from . import _make
from ._make import BOT_ID, TOKEN
from .test_adapter import bot, info

LIMIT_S = 5.0


def _silent_bot() -> object:
    ui = fake(telegram_api.Ui)
    ui.answer_with("getme", lambda token: (_ for _ in ()).throw(ApiError("unavailable", {"via": "bot"})))
    return ui


def test_a_token_change_waiting_for_the_bot_ends_at_the_stop_as_at_its_term(tmp_path):
    h, put = FakeHost(), threading.Event()

    def on_put(adapter: str, secret: int) -> AdapterPut:
        put.set()                                        # бот перезапущен, а называть себя не станет
        return AdapterPut(prev=False)

    h.answer_with("unit.adapter_put", on_put)
    h.answer_with("unit.adapter_settle", lambda adapter, accepted: "off")
    st = _make.stand_tg(tmp_path, host=h, ui=_silent_bot())     # часы стенда стоят: сам срок не наступит
    got: list[BaseException] = []

    def change() -> None:
        try:
            st.api.adapter_put(TOKEN)
        except ApiError as e:
            got.append(e)

    caller = threading.Thread(target=change, daemon=True)
    caller.start()
    assert put.wait(LIMIT_S)
    st.base.halt.set()
    caller.join(LIMIT_S)
    assert not caller.is_alive(), "остановка не разбудила ожидание ответа бота"
    assert len(got) == 1 and (got[0].data.get("why"), got[0].data.get("check")) == ("token", "unreachable")
    assert [c["accepted"] for c in h.calls_of("unit.adapter_settle")] == [False], "итог не назван службе хоста"


@pytest.mark.parametrize("why", ["unreachable", "refused"])
def test_a_refused_enable_on_the_lying_token_names_the_refusal_to_the_host(tmp_path, why):
    h = _make.bot_host()

    def on(adapter: str) -> None:
        for hello in h.restarted:                         # type: ignore[attr-defined]
            hello()

    h.answer_with("unit.adapter_on", on)
    ui = fake(telegram_api.Ui)
    ui.answer("identity", AdapterInfo(provider="telegram", bot_id=BOT_ID, username="dummy_bot", name="DUMMY",
                                      ok=False, why=why))  # type: ignore[arg-type]
    st = _make.stand_tg(tmp_path, host=h, ui=ui)
    with pytest.raises(ApiError) as e:
        st.api.adapter_on()
    assert e.value.data.get("check") == why
    assert [c["accepted"] for c in h.calls_of("unit.adapter_settle")] == [False]
    assert h.secrets == [] and st.api.adapter().on is False   # type: ignore[attr-defined]


def _restarting(h: FakeHost, op: str, after: Callable[[], None] = lambda: None) -> None:
    """`unit.adapter_put | adapter_on` «перезапускает» бота (он называет себя), затем `after`."""
    def started(adapter: str, secret: int | None = None) -> AdapterPut | None:
        for hello in h.restarted:                         # type: ignore[attr-defined]
            hello()
        after()
        return AdapterPut(prev=False) if op == "put" else None
    h.answer_with(f"unit.adapter_{op}", started)


def _host() -> FakeHost:
    h = FakeHost()
    h.restarted = []                                      # type: ignore[attr-defined]
    h.answer_with("unit.adapter_settle", lambda adapter, accepted: "kept")
    return h


@pytest.mark.parametrize("op", ["put", "on"])
def test_a_bot_that_named_itself_before_the_stop_is_an_accepted_verdict(tmp_path, op):
    h, stand = _host(), []
    _restarting(h, op, lambda: stand[0].base.halt.set())    # ответ бота и остановка — разом, ответ раньше
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    stand.append(st)
    got = st.api.adapter_put(TOKEN) if op == "put" else st.api.adapter_on()
    assert (got.on, got.number) == (True, BOT_ID), "ответ бота, пришедший до остановки, потерян"
    assert [c["accepted"] for c in h.calls_of("unit.adapter_settle")] == [True]


@pytest.mark.parametrize("op", ["put", "on"])
def test_a_restart_past_the_host_term_still_waits_for_the_bot_and_names_the_verdict(tmp_path, op):
    h = _host()

    def late() -> None:
        raise HostRefused(HostRefusal(op=f"unit.adapter_{op}", code="timeout"))
    _restarting(h, op, late)
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    got = st.api.adapter_put(TOKEN) if op == "put" else st.api.adapter_on()
    assert (got.on, got.number) == (True, BOT_ID), "перезапуск сверх срока службы хоста — не итог бота"
    assert [c["accepted"] for c in h.calls_of("unit.adapter_settle")] == [True]


def test_a_refused_verdict_of_an_accepted_enable_is_a_warning_and_the_enable_stands(tmp_path, caplog):
    h = _host()
    _restarting(h, "on")
    h.reset("unit.adapter_settle")
    h.refuse("unit.adapter_settle", "failed", why="write")
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    with caplog.at_level(logging.INFO, logger="awgbot.agent.telegram"):
        got = st.api.adapter_on()
    assert (got.on, got.number) == (True, BOT_ID)
    levels = [r.levelno for r in caplog.records if r.name == "awgbot.agent.telegram"]
    assert logging.WARNING in levels and logging.ERROR not in levels, levels
