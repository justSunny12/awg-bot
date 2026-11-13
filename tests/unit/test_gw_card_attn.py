"""Карточка слота: непрочитанное на шлюзе без своего канала — по полю `attn` принятого снимка.

Строка карточки — те же слова, что у события сервера, без имени шлюза в начале; есть только
при поле больше нуля. Поля нет, оно не целое, ноль или снимок не прочитан — строки нет: «не
узнать» — не «ноль», и прежняя карточка остаётся байт в байт.

Цена ошибки: строка по отказу чтения — неправда о шлюзе; строка без поля — карточка,
разошедшаяся с прежней у всех шлюзов; слова, разошедшиеся с событием, — два разных рассказа
об одном.
"""
from __future__ import annotations

import types

import pytest

from awgbot.bot import gwbot
from awgbot.bot.texts.routing import card
from awgbot.render.gateway import server as sw

pytestmark = pytest.mark.unit


def _gw_state(**over) -> dict:
    gw = types.SimpleNamespace(id=1, link_if="awglink", link_port=443, lan_subnets=[], lan_mode=0, label="")
    dev = types.SimpleNamespace(name="NASPi", traffic_rx_month=0, traffic_tx_month=0)
    return {"gateway": gw, "device": dev, "no_bot": True, **over}


def test_the_card_line_is_the_event_words_without_the_gateway_name():
    link = "<a>G</a>"
    for n in (1, 3, 5, 21):
        line, said = sw.notices_unread_line(n), sw.notices_unread(link, n)
        head, tail = said.split(f"{link}: ", 1)
        assert line == head + tail[0].upper() + tail[1:], "слова события — без имени шлюза"
        assert not line.endswith(".")


def test_the_card_shows_the_line_only_by_the_field():
    base = card.gateway_card_text(_gw_state(), [_gw_state()])
    st = _gw_state(attn=3)
    text = card.gateway_card_text(st, [st])
    assert sw.notices_unread_line(3) in text.split("\n")
    assert text.replace(sw.notices_unread_line(3) + "\n", "") == base, "кроме строки — прежняя карточка"
    for none in (0, None, "3", True):
        st = _gw_state(attn=none)
        assert card.gateway_card_text(st, [st]) == base, f"attn={none!r} — строки нет"


class _Services:
    def __init__(self, snap=None, fail: bool = False) -> None:
        self.snap, self.fail = snap if snap is not None else {}, fail

    def gateway_bot_is_off(self, slot: int) -> bool:
        return True

    def gwlink_agent_caps(self, slot: int) -> list[str]:
        return []

    def gwlink_snapshot(self, slot: int) -> dict:
        if self.fail:
            raise RuntimeError("DUMMY: база не прочитана")
        return self.snap


@pytest.mark.parametrize("snap,want", [({"attn": 4}, 4), ({"attn": 0}, None), ({}, None), ({"attn": "4"}, None),
                                       ({"attn": True}, None), ({"attn": -2}, None)])
async def test_the_mark_carries_the_count_only_when_it_is_known(snap, want):
    st = await gwbot.mark(_Services(snap), {"gateway": types.SimpleNamespace(id=1)})
    assert st.get("attn") == want and st["no_bot"] is True


async def test_a_refused_snapshot_read_gives_no_count():
    svc = _Services(fail=True)
    assert gwbot._attn(svc, 1) is None
    assert gwbot._attn(object(), 1) is None, "чтения снимка нет вовсе — числа нет"
