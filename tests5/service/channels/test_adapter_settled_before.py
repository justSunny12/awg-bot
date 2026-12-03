"""Запись адаптера, когда итог уже вынесен или адаптер выключают посреди ответа бота: повтор итога «не принят»
(`idle` службы хоста) после остановки агента между её ответом и записью; ответ бота, начатый до выключения.

Цена ошибки: служба хоста выключила адаптер (прежнего токена не было), а агент после перезапуска пишет «включён» —
юнит бота снят, события ждут подписчика, которого нет, до следующего токена; ответ бота, пришедший во время
выключения, оставляет «включён» и слово о Telegram от остановленного бота.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.core.unit.model import UnitState
from tests5.kit import fake

from . import _make
from ._make import BOT_ID, TOKEN
from .test_adapter_lay import _stand, bot, hello, info, settles
from .test_adapter_lay_host import Stopped, _laid_over_old, _rebuilt

ON = UnitState("active", "enabled", "success")
OFF = UnitState("inactive", "disabled", "success")
UNKNOWN = UnitState("", "", "")


@pytest.fixture
def host():
    return _make.bot_host()


def _stopped_after_the_host_answer(st, host) -> None:
    """Служба хоста итог «не принят» исполнила, агент остановлен до записи; дальше повтор отвечает `idle`."""
    host.reset("unit.adapter_settle")

    def stopped(adapter: str, accepted: bool) -> str:
        raise Stopped
    host.answer_with("unit.adapter_settle", stopped)
    with pytest.raises(Stopped):
        hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    host.reset("unit.adapter_settle")
    host.answer("unit.adapter_settle", "idle")


def _first_lay(tmp_path, host):
    """Шлюз: первый токен положен, прежнего не было — отказ итога выключает адаптер."""
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    return st


def test_a_repeated_refusal_after_the_adapter_was_switched_off_records_it_off(tmp_path, host):
    st = _first_lay(tmp_path, host)
    _stopped_after_the_host_answer(st, host)
    host.answer("unit.state", OFF)
    again = _rebuilt(st, host, bot(info(BOT_ID)))
    again.adapter_up()
    now = again.adapter()
    assert (now.on, now.waiting, now.refused) == (False, False, True), now
    assert [c["name"] for c in host.calls_of("unit.state")] == ["awg-bot.service"]


def test_a_repeated_refusal_with_the_previous_bot_back_records_it_on(tmp_path, host):
    st = _laid_over_old(tmp_path, host)
    _stopped_after_the_host_answer(st, host)
    host.answer("unit.state", ON)
    again = _rebuilt(st, host, bot(info(BOT_ID)))
    again.adapter_up()
    now = again.adapter()
    assert (now.on, now.number, now.waiting, now.refused) == (True, 0, False, True), now


@pytest.mark.parametrize("unknown", ["empty", "refused"])
def test_a_unit_state_not_known_keeps_the_wait_and_the_next_hello_asks_again(tmp_path, host, unknown):
    st = _first_lay(tmp_path, host)
    _stopped_after_the_host_answer(st, host)
    if unknown == "empty":
        host.answer("unit.state", UNKNOWN)
    else:
        host.refuse("unit.state", "unavailable")
    ui = bot(info(BOT_ID))
    again = _rebuilt(st, host, ui)
    again.adapter_up()
    assert again.adapter().waiting, "итог записан по догадке, а не по состоянию юнита"
    host.reset("unit.state")
    host.answer("unit.state", OFF)
    again.adapter_up()
    now = again.adapter()
    assert (now.on, now.waiting, now.refused) == (False, False, True), now
    assert settles(host) == [False, False, False]
    assert ui.ops() == [], "о вынесенном итоге спрошен бот"


def test_a_bot_answer_begun_before_the_adapter_was_switched_off_does_not_switch_it_on(tmp_path, host):
    host.answer("unit.adapter_off", True)
    st = _stand(tmp_path, host)
    ui = fake(telegram_api.Ui)

    def identity():
        st.api.adapter_off()                       # выключение легло, пока бот отвечал
        return info(BOT_ID)
    ui.answer_with("identity", identity)
    hello(st, ui)
    now = st.api.adapter()
    assert (now.on, now.heard) == (False, None), now


def test_a_bot_answer_after_the_switch_off_is_recorded_as_before(tmp_path, host):
    host.answer("unit.adapter_off", True)
    st = _stand(tmp_path, host)
    st.api.adapter_off()
    hello(st, bot(info(BOT_ID)))
    now = st.api.adapter()
    assert (now.on, now.number, now.heard) == (True, BOT_ID, "ok"), now
