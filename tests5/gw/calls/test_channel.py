"""Вызов через настоящий канал шлюза: слово `call` от подставного сервера, ответ `ret` по проводу.

Цена ошибки: ответ на действие, которое рвёт связь под собой («Восстановить» переподнимает линк), пропадал бы
вместе с сессией — сервер не узнал бы исхода, и человек нажал бы снова; длинное действие держало бы очередь слов
сессии — документ, ключи и следующий вызов ждали бы его конца.
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from awgbot.agent.gw.calls.part import Part
from awgbot.agent.kernel.wiring import Halt
from tests5.gw.channel._make import Ch, wait

from ._kit import CID, WAIT_S, Rig, req


class _Late:
    """Договор канала, собранного после части: часть получает его до сборки стенда."""

    def __init__(self) -> None:
        self.ch: Ch | None = None

    def __getattr__(self, name: str) -> Any:
        assert self.ch is not None
        return getattr(self.ch.api, name)


@pytest.fixture
def world(tmp_path):
    rig = Rig(opened=False)
    late = _Late()
    part = Part(channel=late, identity=rig.part._identity, seat=rig.seat, halt=Halt())           # type: ignore[arg-type]
    ch = Ch(tmp_path / "ch")
    ch.scene.parts.append(part)
    late.ch = ch
    yield rig, ch
    rig.t.slow_go.set()
    ch.close()


def _call(srv, body: dict, cid: str = CID) -> None:
    srv.say("call", {"id": cid, "req": json.dumps(body)})


def test_a_read_comes_back_as_ret_under_the_call_number(world):
    rig, ch = world
    srv = ch.open()
    _call(srv, req("t.look", ident=4))
    got = srv.take("ret")
    assert got.body["id"] == CID and json.loads(got.body["resp"]) == {"jsonrpc": "2.0", "id": 4, "result": 7}


def test_the_answer_to_an_action_cut_off_by_the_session_arrives_in_the_next(world):
    rig, ch = world
    srv = ch.open()
    _call(srv, req("t.slow", idem="restore-1"))
    assert rig.t.slow_in.wait(WAIT_S)
    srv.peer.close()                                  # действие рвёт связь под собой
    assert wait(lambda: not ch.api.state().online)
    rig.t.slow_go.set()
    ch.redial()
    srv = ch.open()
    got = srv.take("ret")
    assert json.loads(got.body["resp"])["result"] == 1, "ответ на действие пропал с сессией"


def test_a_long_action_does_not_hold_the_next_words(world):
    rig, ch = world
    srv = ch.open()
    _call(srv, req("t.slow", idem="s", ident=1))
    assert rig.t.slow_in.wait(WAIT_S)
    _call(srv, req("t.look", ident=2), cid="1111111111111111")
    got = srv.take("ret")
    assert got.body["id"] == "1111111111111111", "чтение ждало длинного действия"
    rig.t.slow_go.set()
    assert srv.take("ret").body["id"] == CID
