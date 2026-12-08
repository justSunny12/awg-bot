"""Команда подключения заново (`join_command`) — только до кода и до срока.

Цена ошибки: после переключения стороны сервера «живая» шлюзовая сторона линка — уже постоянные ключи слота;
команда, собранная из неё, несёт постоянный закрытый ключ шлюзовой стороны (из него выводится ключ канала), и
клиент, перерисовывающий сообщение подключения, унёс бы его в чат. После срока команда ведёт в закрытую заявку.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import jointoken

from .._make import link_name
from ._make import JOIN_TTL_S, accepted, link_steps
from .test_session import _connected, _finished


def test_the_command_is_given_again_while_the_join_waits(w):
    issued = w.issue()
    assert w.slots.join(1).state == "waiting"
    assert w.slots.join_command(1, issued.join.id) == issued.command


def test_the_command_is_given_again_while_the_gateway_is_connected(w):
    j, _gw, _s, _eph = _connected(w)
    assert w.slots.join(1).state == "connected"
    got = w.slots.join_command(1, j.id)
    assert got is not None and jointoken.decode(jointoken.find(got) or "").join_id == j.id


def test_no_command_after_the_code(w):
    j = accepted(w)
    assert w.slots.join(1).state == "accepted"
    assert w.slots.join_command(1, j.id) is None, "команда после кода"


def test_no_command_once_the_keys_are_fixed(w):
    j, _gw, _live = _finished(w)
    assert ("link.slot_rekey", "commit") in link_steps(w, link_name(1))
    assert w.slots.join(1).state == "linked"
    assert w.slots.join_command(1, j.id) is None, "команда из постоянных ключей слота"


def test_no_command_after_the_hour_even_before_the_tick(w):
    issued = w.issue()
    w.clock.shift(seconds=JOIN_TTL_S + 1)
    assert w.slots.join(1).state == "waiting", "такт сроков ещё не прошёл (тест не про то)"
    assert w.slots.join_command(1, issued.join.id) is None, "команда после срока"
