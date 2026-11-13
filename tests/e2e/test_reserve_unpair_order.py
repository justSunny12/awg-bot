"""«🗑 Удалить резерв» → «Да, удалить»: своя проверка — до слова второй стороне.

Пока диалог открыт, мог начаться переезд. «Да, удалить» в переезде отвечает отказом и слова
`gone` второй стороне не шлёт; без переезда — `gone` уходит и пара снимается, как прежде.

Цена ошибки: вторая сторона сняла свою половину пары, а эта отказала и осталась в паре — её
пользователи у гостя без автомата и без возврата, или пользователи этого сервера без VPN.
"""
from __future__ import annotations

import pytest

from awgbot.bot.handlers.settings.reserve import unpairing as up_h
from awgbot.runtime import pairlink

from tests.e2e.test_reserve_ui import _cb, _nav, _thin, paired, ui
from tests.integration import _reserve_common as rc

pytestmark = pytest.mark.e2e
rsv = rc.rsv
__all__ = ["paired", "ui"]


@pytest.fixture()
def words(monkeypatch) -> list[str]:
    sent: list[str] = []

    async def send(kind, body=None):
        sent.append(kind)
        return True
    monkeypatch.setattr(pairlink, "send", send)
    return sent


@pytest.mark.parametrize("side, state", [("out", "away"), ("out", "leaving"), ("in", "serving"), ("in", "taking")])
async def test_yes_while_a_move_began_refuses_without_gone(services, paired, fake_bot, words, side, state):
    nav = _nav(fake_bot)
    await _thin(services)(up_h.unpair_ask, _cb(nav, fake_bot))   # диалог открыт без переезда
    if side == "out":
        services.reserve_set_out(state)
    else:
        services.reserve_set_in(state)
    cb = _cb(nav, fake_bot)
    await _thin(services)(up_h.unpair_yes, cb)
    assert "gone" not in words, f"{side}={state}: второй стороне ушло «пара снята», а здесь отказ"
    assert services.reserve_paired()
    assert cb.answers and cb.answers[-1][1] is True, f"отказ не всплывашкой: {cb.answers}"


async def test_yes_without_a_move_sends_gone_and_unpairs(services, paired, fake_bot, words):
    nav = _nav(fake_bot)
    await _thin(services)(up_h.unpair_ask, _cb(nav, fake_bot))
    await _thin(services)(up_h.unpair_yes, _cb(nav, fake_bot))
    assert words == ["gone"] and not services.reserve_paired()
