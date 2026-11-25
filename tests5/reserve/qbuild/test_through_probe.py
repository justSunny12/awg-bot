"""Сквозной случай «проба голосующего»: датаграмма на шов ответчика, ответ источнику, счёт и карточка."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.probe import Reply
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild._make import SRC_PORT, make, watched
from tests5.reserve.qlead._make import T


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def test_a_voter_probe_is_answered_to_its_source(tmp_path, caplog):
    """Цена ошибки: голосующий не получает ответа и считает лидера пропавшим при живом сервере."""
    b = make(tmp_path).enable().confirm()
    role = b.built.lead.role()
    reply = b.probe("a1")
    data, to = b.out[-1]
    assert to == (str(qaddrs.node_addr("a", "a1")), SRC_PORT)
    assert Reply.parse(data) == reply and reply is not None
    assert (reply.l, reply.e, reply.s, reply.r) == ("a", b.rig.jrn.epoch, b.seq, role)
    assert reply.v == 3


def test_probes_of_all_voters_make_the_leader_lead(tmp_path, caplog):
    """Цена ошибки: пробы дошли до ответчика, а счёт их не видит — лидер ограждён при полном «да»."""
    b = make(tmp_path).enable().confirm()
    for node in ("a1", "b", "a2"):
        assert b.probe(node) is not None
    b.q.tick()
    assert b.rig.state() == "leading"
    mine = b.q.mine()
    assert mine is not None and mine.yes == 3 and mine.role == "lead"
    assert [m.node for m in mine.members] == ["b", "a1", "a2"]
    assert all(m.age is not None and m.age <= T.yes_window_s and not m.silent for m in mine.members)


def test_the_card_prefers_the_probe_view_to_the_gateway_word(tmp_path, caplog):
    """Цена ошибки: слово шлюза по каналу перебивает его пробу — карточка показывает «не видит» при живых пробах."""
    b = make(tmp_path).leading()
    part = b.q.st_part()
    kind: Any = "qview"
    b.q.gw_word(1, Message(kind, words.encode(QView(l="a", g=part.g, w="uns", since="", e=b.rig.jrn.epoch))))
    stored = b.built.gw.get("a1")
    assert stored is not None and stored.w == "uns"
    mine = b.q.mine()
    assert mine is not None and {m.node: m.view for m in mine.members}["a1"] == "see"
