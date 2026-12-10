"""Проба жизни сервера со стороны сервера: на `ping` шлюза в обычной сессии — `pong` той же сессией, сессия цела; часть,
назвавшая `ping`, — ошибка сборки (ответ на пробу — дело самого канала).

Цена ошибки: сервер молчит на пробу — шлюз считает его отказавшим и рвёт сессию раз в несколько минут, у всех
шлюзов сразу.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots.channel import inbound

from ._make import alive_word


def test_a_ping_is_answered_with_a_pong_and_the_session_stays(w):
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    for _ in range(2):
        assert conn.send(gw.word("ping", {}))
        assert conn.take().kind == "pong"
    assert alive_word(w, conn, gw), "сессия не пережила пробу"


def test_a_part_naming_the_ping_is_an_assembly_error():
    class Part:
        def kinds(self) -> tuple[str, ...]:
            return ("ping",)
    with pytest.raises(AssemblyError):
        inbound.table(None, [("x", Part())])  # type: ignore[arg-type, list-item]
