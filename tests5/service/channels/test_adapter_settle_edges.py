"""Сверка записи адаптера сервера с юнитом на старте."""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram.build import RECONCILE
from awgbot.core.unit.model import UnitState

from . import _make
from ._make import BOT_ID
from .test_adapter import bot, info

ON = UnitState("active", "enabled", "success")
OFF = UnitState("inactive", "disabled", "success")
UNKNOWN = UnitState("", "", "")
STRANGE = UnitState("active", "", "success")


@pytest.fixture
def host():
    return _make.bot_host()


def _unit(host, state):
    host.reset("unit.state")
    host.answer("unit.state", state)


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
