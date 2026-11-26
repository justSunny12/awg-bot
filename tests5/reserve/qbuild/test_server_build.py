"""Одна сборка кворума сервера: автоматы кандидата названы движку, двери оборота названы долгой задаче, слова идут
по таблице в порядке «лидер, кандидат её линии, кандидат своей линии», у каждого вида слова есть приёмник."""
from __future__ import annotations

import dataclasses
from typing import Any, Callable, Mapping

import pytest

from awgbot.agent.reserve.fsm.views import CandView, QBackView
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, M_LEN
from awgbot.agent.reserve.quorum.cand_hold import CandHold
from awgbot.agent.reserve.quorum.own_voter import OwnVoters
from awgbot.agent.wire.gwchan import kinds as gw_kinds
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.pair import guest as guest_wire
from awgbot.agent.wire.pair import words as pair_words
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import (QKINDS, AwgOpt, ProbeParams, QMem, QMemOk, QPause, QProbe, QShare, QState,
                                            QTakeNo, QTakeOk, QView)
from tests5.reserve.qbuild._make import Bench, lines, make, watched
from tests5.reserve.qcand._facts import qf
from tests5.reserve.qcand._facts import word as qkeys_word
from tests5.reserve.qprobe._make import ROW_HOST, key


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def msg(word: Any) -> Message:
    kind: Any = word.KIND
    body: Any = words.encode(word)
    return Message(kind, body)


# ── автоматы и двери ─────────────────────────────────────────────────────────
def test_both_candidate_machines_are_named_before_the_engine_starts(tmp_path, caplog):
    """Цена ошибки: шаг старта движка и чтения соседей падают на автомате, которого сборка не назвала."""
    b = make(tmp_path, start=False)
    view = b.rig.engine.view
    assert view(CandView).taking is None and view(QBackView).taking is None
    b.rig.engine.start()
    b.round()
    assert view(CandView).taking is None and view(QBackView).taking is None


def test_the_turn_of_the_long_task_asks_and_calls_both_candidate_sides(tmp_path, caplog):
    """Цена ошибки: сроки машин кандидата ждут такта — решение о переезде опаздывает на его период."""
    b = make(tmp_path)
    asked: list[str] = []
    called: list[str] = []
    for name in ("cand", "qback"):
        side = getattr(b.built, name)
        side.wait_s = lambda name=name: asked.append(name)
        side.due = lambda name=name: called.append(name)
    b.turn()
    assert called == ["cand", "qback"], "оборот зовёт сторону её линии, затем сторону своей линии в отъезде"
    assert set(asked) == {"cand", "qback"}, "срок каждой стороны спрошен: он укорачивает ожидание оборота"


def test_the_hold_mark_of_the_candidate_holder_is_named_to_the_own_voters_once(tmp_path, caplog, monkeypatch):
    """Цена ошибки: проба своего голосующего идёт без отметки удержания — её лидер огораживается, пока я вижу."""
    named: list[Any] = []
    real = OwnVoters.hold_by

    def hold_by(self: Any, mark: Any) -> None:
        named.append(mark)
        real(self, mark)
    monkeypatch.setattr(OwnVoters, "hold_by", hold_by)
    make(tmp_path)
    assert len(named) == 1 and isinstance(named[0].__self__, CandHold)
    assert named[0](0.0) is False, "машины нет — отметки нет"


def test_her_leaders_word_about_her_line_passes_the_leader_and_reaches_the_candidate(tmp_path, caplog):
    """Цена ошибки: слово её лидера «следую, держатель — ты» берёт лидер своей линии — эпоха ей не возвращается."""
    b = make(tmp_path)
    b.q.word_in(QState(l="b", e=5, holder="peer", r="follower"))
    back = [w for w in b.words(QState) if w.l == "b"]
    assert [(w.holder, w.e) for w in back] == [("peer", 6)], "кандидат её линии ответил отметкой эпохи"
    assert lines(caplog, "qword_unrouted") == []


# ── у каждого вида слова есть приёмник ───────────────────────────────────────
def _probe() -> QProbe:
    params = ProbeParams(addr=qaddrs.node_addr("b", "a"), priv=key(1), opts=(AwgOpt("Jc", "4"),), peer_pub=key(2),
                         psk=key(3), allowed=qaddrs.responder_addr("b"), endpoint=f"{ROW_HOST}:443")
    return QProbe(l="b", g=1, probe=params)


PAIR: dict[str, Callable[[Bench], Any]] = {
    "qmem": lambda b: QMem("b", 1, b.her_form().members),
    "qmem_ok": lambda b: QMemOk("a", b.q.st_part().g),
    "qprobe": lambda b: _probe(),
    "qkeys": lambda b: qkeys_word(poly=3, l="b"),
    "qkeys_ok": lambda b: b.ok_word(),
    "qview": lambda b: QView(l="a", g=1, w="see", since="", e=1),
    "qstate": lambda b: QState(l="a", e=b.rig.jrn.epoch, holder="peer", r="follower"),
    "qpause": lambda b: QPause(l="b", until="", dur=30),
}
OWN_GW: dict[str, list[Any]] = {
    "qview": [QView(l="a", g=1, w="see", since="", e=1), QView(l="a", g=1, w="see", since="", e=1, t="r")],
    "qtake_ok": [QTakeOk("a", 1, 1)],
    "qtake_no": [QTakeNo("a", 1, 1, "seen")],
}
GUEST: dict[str, Any] = {
    "qview": QView(l="b", g=1, w="uns", since="", e=1),
    "qtake_ok": QTakeOk("b", 1, 1),
    "qtake_no": QTakeNo("b", 1, 1, "seen"),
    "qshare": QShare(l="b", q_gen=3, x=1 + GATEWAY_X0, y=(b"\xe1" * M_LEN).hex(), qf=qf(3)),
}


def _gateway_quorum_kinds() -> list[str]:
    """Виды семейства кворума, которые шлёт шлюз по каналу конфигурации, — по словарю провода."""
    table: Mapping[Any, Any] = gw_kinds.WORDS
    return sorted(str(k) for k, w in table.items()
                  if dataclasses.asdict(w)["side"] == "gateway" and dataclasses.asdict(w)["family"] == "quorum")


def test_every_pair_channel_quorum_kind_has_a_receiver(tmp_path, caplog):
    """Цена ошибки: слово второй стороны уходит в строку «никто не взял» — её состав, ключи либо пауза потеряны."""
    b = make(tmp_path).enable()
    kinds = sorted(k for k, cls in pair_words.KINDS.items() if cls in QKINDS.values())
    assert set(kinds) <= set(PAIR), f"у вида нет слова-образца: {sorted(set(kinds) - set(PAIR))}"
    for kind in kinds:
        assert b.built.routes.pair(PAIR[kind](b)) is True, kind
    assert lines(caplog, "qword_unrouted") == []


def test_every_quorum_kind_of_an_own_gateway_has_a_receiver(tmp_path, caplog):
    """Цена ошибки: ответ своего шлюза на «забираю своих» не берёт никто — возврат по кворуму не состоится."""
    b = make(tmp_path).enable()
    kinds = _gateway_quorum_kinds()
    assert kinds and set(kinds) <= set(OWN_GW), f"у вида нет слова-образца: {sorted(set(kinds) - set(OWN_GW))}"
    for kind in kinds:
        for word in OWN_GW[kind]:
            assert b.q.gw_word(1, msg(word)) == ()
    assert lines(caplog, "gwword_unrouted") == [] and lines(caplog, "gw_port_failed") == []


def test_every_quorum_kind_of_a_guest_channel_gateway_has_a_receiver(tmp_path, caplog):
    """Цена ошибки: голос либо точка шлюза основы теряются — кандидат её линии не решает."""
    b = make(tmp_path)
    kinds = sorted(k for k, sender in guest_wire.SENDER.items() if sender == "gateway" and k in QKINDS)
    assert kinds and set(kinds) <= set(GUEST), f"у вида нет слова-образца: {sorted(set(kinds) - set(GUEST))}"
    for kind in kinds:
        b.q.guest_word_in(1, GUEST[kind])
    assert lines(caplog, "guestword_unrouted") == []


def test_a_guest_channel_word_nobody_takes_is_a_line_without_the_body(tmp_path, caplog):
    """Цена ошибки: слово о чужой линии молча пропадает — расхождение линий сторон не видно в журнале."""
    b = make(tmp_path)
    b.q.guest_word_in(2, QView(l="a", g=1, w="uns", since="", e=1))
    b.q.guest_word_in(2, QPause(l="b", until="", dur=30))
    assert lines(caplog, "guestword_unrouted") == [("guestword_unrouted", 2, "qview"),
                                                  ("guestword_unrouted", 2, "qpause")]
