"""Лидер кворума гостя: слово хозяина о составе — память, событие автомату, машина."""
from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.reserve.quorum.model import GuestMembers
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.words import DEFAULT_PORT

from ._make import KEY, LOGGER, MEMBERS, T, WG, codes, make

NONE = (KEY, Event(WG, GuestMembers(None, (), None, 0)))


def _hold(rig) -> bool:
    fenced = rig.data().fenced
    return fenced is not None and fenced.hold


@pytest.mark.parametrize("l, members", [(None, MEMBERS), ("a", ()), ("a", ("a", "a1"))],
                         ids=["no_line", "empty", "no_leader_node"])
def test_a_word_without_a_usable_set_keeps_waiting(tmp_path, caplog, l, members):
    """Цена ошибки: гость считает голоса по составу, в котором нет его самого, либо снимает ожидание без состава."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    for _ in range(3):
        rig.word(l, members)
    assert rig.side.phase() == "waiting" and rig.side.st_part() is None
    assert _hold(rig) and "T36" not in rig.rules()
    assert codes(caplog).count("guest_set_none") == 1
    assert rig.sent[-1] == NONE


def test_a_set_from_the_host_lifts_the_hold_and_starts_voting(tmp_path, caplog):
    """Цена ошибки: гость с составом так и ждёт его, и права записи ему не вернёт никакое большинство."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    at = rig.clock.moment()
    rig.word().word()
    assert rig.side.phase() == "voting" and rig.rules() == ["T35", "T36"]
    assert rig.data().fenced == Fenced(since=at, told=False, start=True, hold=False)
    assert rig.side.st_part() == StQuo(l="a", g=1, members=MEMBERS, active=True, why=(), port=8790, tm=T.digits())
    assert rig.sent[0] == (KEY, Event(WG, GuestMembers("a", MEMBERS, None, 8790)))
    assert codes(caplog).count("guest_set") == 1


def test_only_the_set_lifts_the_hold(tmp_path):
    """Цена ошибки: ожидание состава снимает такт или чужая проба, и гость пишет без голосующих."""
    rig = make(tmp_path, epoch=0)
    rig.side.tick()
    assert rig.see("a", "a1") == [None, None]
    rig.shift(400)
    rig.side.tick()
    rig.side.due()
    assert _hold(rig) and rig.rules() == ["T35"] and rig.roles == [("fenced", "fence_start")]


def test_a_set_without_a_fence_in_the_row_just_starts_voting(tmp_path):
    """Цена ошибки: состав ставит ограждение гостю, который держит эпоху по решению."""
    rig = make(tmp_path).word()
    assert rig.rules() == [] and rig.side.phase() == "voting" and rig.data().fenced is None


def test_a_word_without_the_line_after_a_set_stops_the_voting(tmp_path):
    """Цена ошибки: гость отвечает на пробы по составу, который хозяин уже снял."""
    rig = make(tmp_path, epoch=0).word()
    rig.see("a")
    rig.word(None)
    assert rig.side.phase() == "waiting" and rig.side.st_part() is None
    assert rig.see("a", "a1") == [None, None] and rig.side.wait_s() is None
    rig.side.tick()
    assert rig.data().fenced is not None and rig.roles == [("fenced", "fence_start")]


def test_a_set_longer_than_the_limit_is_cut(tmp_path):
    """Цена ошибки: слово хозяина любой длины целиком оседает в памяти и в событии."""
    many = ("a", "b", *(f"a{n}" for n in range(1, 64)))
    assert len(many) == 65
    rig = make(tmp_path, epoch=0).word(members=many)
    st = rig.side.st_part()
    assert st is not None and st.members == many[:64]


@pytest.mark.parametrize("port", [0, 70000])
def test_a_port_out_of_range_is_the_default_one(tmp_path, port):
    """Цена ошибки: ответчик гостя открывается на порту, которого нет."""
    rig = make(tmp_path, epoch=0).word(port=port)
    st = rig.side.st_part()
    assert st is not None and st.port == DEFAULT_PORT
    assert rig.sent[0][1].body.port == DEFAULT_PORT


def test_digits_come_from_the_word_and_default_without_them(tmp_path):
    """Цена ошибки: гость считает сроки не теми цифрами, что голосующие линии."""
    rig = make(tmp_path, epoch=0).word()
    st = rig.side.st_part()
    assert st is not None and st.tm == T.digits()
    own = replace(T.digits(), down_seconds=20)
    rig.word(timing=own)
    st = rig.side.st_part()
    assert st is not None and st.tm == own


def test_a_new_set_takes_the_new_node_and_keeps_the_count(tmp_path):
    """Цена ошибки: смена состава обнуляет счёт, и гость лишается кворума на ровном месте."""
    rig = make(tmp_path, epoch=0).word()
    assert rig.see("a3") == [None]
    rig.see("a", "a1")
    rig.word(members=(*MEMBERS, "a3"))
    (reply,) = rig.see("a3")
    assert reply is not None and reply.y == 3 and reply.v == 4


def test_a_failed_event_keeps_the_set_and_the_tick_repeats_it(tmp_path, caplog):
    """Цена ошибки: отказ базы на слове хозяина оставляет гостя ждать состав, который у него уже есть."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    rig.send_fail.add(WG)
    rig.word()
    assert rig.side.phase() == "voting" and _hold(rig)
    rig.side.tick()
    rig.side.tick()
    assert _hold(rig) and codes(caplog).count("guest_word_failed") == 1
    rig.send_fail.clear()
    rig.side.tick()
    assert not _hold(rig) and rig.rules() == ["T35", "T36"]
    body = rig.sent[-2][1].body if rig.sent[-1][1].kind != WG else rig.sent[-1][1].body
    assert body == GuestMembers("a", MEMBERS, T.digits(), 8790)
