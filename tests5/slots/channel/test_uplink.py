"""Аплинк шлюза молчит при живом линке — сервер заводит его пир в ядре заново (такт `slots.terms`, `channel/uplink.py`).

Цена ошибки: часы шлюза поправлены назад — и VPN за шлюзом стоит столько, на сколько они спешили; или, наоборот, сервер
рвёт пиры, с которыми всё в порядке.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from awgbot.agent.peers.model import Live
from awgbot.agent.slots.channel import facts, uplink
from awgbot.proto.types import Bytes, Net4

SILENT = timedelta(seconds=uplink.SILENT_S + 1)


@pytest.fixture
def renewed(w):
    """Слот с живой сессией; список — заведённые заново пиры, у них рукопожатия больше нет, как в ядре."""
    got: list[tuple[str, str]] = []

    def renew(iface, pub):
        got.append((iface, pub))
        w.low.live[iface] = [Live(pub=p.pub, endpoint=p.endpoint, allowed=p.allowed, rx=Bytes(0), tx=Bytes(0),
                                  handshake=None if p.pub == pub else p.handshake) for p in w.low.live[iface]]
        return True
    w.low.peers.answer_with("renew", renew)
    w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    return got


def _wire(w):
    device = w.built.api._ctx.store.rows.get(1).device
    return next(x for x in w.devices.wire() if x.device == device)


def _uplink(w, age, others=()):
    """Пир аплинка с рукопожатием `age` назад (`None` — не было) и прочие пиры того же интерфейса."""
    x = _wire(w)

    def peer(pub, ago):
        at = None if ago is None else w.clock.clock.moment(w.clock.now() - ago)
        return Live(pub=pub, endpoint=None, allowed=(Net4("10.8.0.9/32"),), handshake=at, rx=Bytes(1), tx=Bytes(1))
    w.low.live[str(x.iface)] = [*(peer(p, a) for p, a in others), peer(x.public_key, age)]
    return str(x.iface), str(x.public_key)


def _look(w, times=1):
    for _ in range(uplink.EVERY * times):
        w.tick("slots.terms")


def test_a_silent_uplink_of_a_live_gateway_is_renewed_once_per_silence(w, renewed):
    up = _uplink(w, SILENT, others=[("DUMMY", timedelta(0))])
    _look(w)
    assert renewed == [up], "тронут чужой пир или не тронут аплинк"
    _look(w, 3)
    assert renewed == [up], "пир без рукопожатия заводится снова и снова"
    _uplink(w, timedelta(0))
    _look(w)
    _uplink(w, SILENT)
    _look(w)
    assert renewed == [up, up], "новое молчание не замечено"


@pytest.mark.parametrize("age", [timedelta(0), timedelta(seconds=uplink.SILENT_S - 1), None])
def test_a_living_or_never_shaken_uplink_is_left_alone(w, renewed, age):
    _uplink(w, age)
    _look(w)
    assert renewed == []


def test_a_silent_link_says_nothing_about_the_uplink(w, renewed):
    """Шлюз пропал целиком: метка времени ни при чём."""
    _uplink(w, SILENT)
    w.live(1, age=timedelta(seconds=facts.FRESH_S + 1))
    _look(w)
    assert renewed == []


def test_a_slot_without_a_session_is_not_judged_beside_a_live_one(w, renewed):
    up = _uplink(w, SILENT)
    w.usable_slot(2)
    w.live(2)
    away = str(next(x for x in w.devices.wire() if x.device == w.built.api._ctx.store.rows.get(2).device).public_key)
    mine = w.low.live[up[0]][0]
    w.low.live[up[0]].append(replace(mine, pub=away))
    _look(w)
    assert renewed == [up]


def test_a_stranger_long_silent_is_nobody_s_uplink(w, renewed):
    _uplink(w, timedelta(0), others=[("DUMMY", timedelta(hours=5))])
    _look(w)
    assert renewed == []


def test_without_a_session_the_kernel_is_not_even_asked(w, renewed):
    _uplink(w, SILENT)
    w.built.api._ctx.parts.channel.drop(1)
    before = len(w.low.peers.calls_of("show"))
    _look(w)
    assert renewed == [] and len(w.low.peers.calls_of("show")) == before


def test_the_interface_is_read_once_in_four_ticks(w, renewed):
    iface, _ = _uplink(w, timedelta(0))
    before = [c for c in w.low.peers.calls_of("show") if c["iface"] == iface]
    _look(w, 2)
    after = [c for c in w.low.peers.calls_of("show") if c["iface"] == iface]
    assert len(after) - len(before) == 2


def test_an_unread_kernel_is_not_a_silence_and_not_an_error(w, renewed):
    _uplink(w, SILENT)
    w.peers_fail("show")
    for _ in range(uplink.EVERY):
        w.built.api._ctx.parts.channel.uplinks()          # мимо такта: он проглотил бы и чужую ошибку
    assert renewed == []
    w.peers_heal("show")
    _look(w)
    assert len(renewed) == 1
