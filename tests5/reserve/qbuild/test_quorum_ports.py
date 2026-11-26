"""Порты слотов и пауза `ServerQuorum`: сессия шлюза, снимок, раздел, сбой тела порта."""
from __future__ import annotations

from typing import Any, cast

import pytest

from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QPause, QView
from tests5.reserve.qbuild import _sides
from tests5.reserve.qbuild._make import lines, make, snapshot, watched

QUO = QuoSnap(w="see", since="", g=1, e=1, q=1, qf="ab" * 8)


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def view_msg() -> Message:
    kind: Any = "qview"
    return Message(kind, words.encode(QView(l="a", g=1, w="see", since="", e=1)))


# ── сессия своего шлюза ──────────────────────────────────────────────────────
def test_an_opened_gateway_session_is_alive_and_gets_no_words(tmp_path, caplog):
    """Цена ошибки: сторона кандидата считает канал шлюза мёртвым и не спрашивает его голос."""
    b = make(tmp_path)
    assert b.q.gw_opened(1, "5.0.0") == ()
    assert b.built.gw.alive(1) and not b.built.gw.alive(2)


def test_a_closed_gateway_session_is_not_alive_but_its_view_stays(tmp_path, caplog):
    """Цена ошибки: закрытие сессии стирает последний взгляд шлюза — карточка пустеет на каждом разрыве."""
    b = make(tmp_path)
    b.q.gw_opened(1, "5.0.0")
    b.q.gw_word(1, view_msg())
    b.q.gw_closed(1)
    assert not b.built.gw.alive(1) and b.built.gw.get("a1") is not None


def test_a_gateway_opened_during_a_pause_is_told_what_is_left_of_it(tmp_path, caplog):
    """Цена ошибки: шлюз, подключившийся посреди паузы, считает молчание лидера отказом."""
    b = make(tmp_path).enable().confirm()
    b.q.pause(60)
    said = b.words(QPause)
    assert [w.dur for w in said] == [60], "второму серверу"
    assert [(slot, kind, body["dur"]) for slot, kind, body in b.gw_said()] == [(1, "qpause", 60), (2, "qpause", 60)]
    b.rig.shift(20)
    opened = b.q.gw_opened(1, "5.0.0")
    assert [(kind, body["dur"]) for kind, body in opened] == [("qpause", 40)]
    b.q.pause_cancel()
    assert b.words(QPause)[-1].dur == 0
    assert [(slot, body["dur"]) for slot, _, body in b.gw_said()[-2:]] == [(1, 0), (2, 0)]
    assert b.q.gw_opened(2, "5.0.0") == ()


def test_pause_and_its_cancel_reach_the_pause_body(caplog):
    """Цена ошибки: перезапуск службы идёт без слова о паузе — голосующие считают лидера пропавшим."""
    w = _sides.make()
    w.q.pause(60)
    w.q.pause_cancel()
    assert w.calls == [("pause.pause", (60,)), ("pause.cancel", ())]


def test_opening_marks_the_gateway_then_asks_the_pause(caplog):
    """Цена ошибки: ответные слова сессии шлюза — не те, что отдала пауза."""
    w, word = _sides.make(), ("qpause", {"l": "a", "until": "", "dur": 5})
    w.answers["pause.opened"] = (word,)
    assert w.q.gw_opened(2, "5.0.0") == (word,)
    assert w.calls == [("gw.opened", (2,)), ("pause.opened", ())]


def test_a_gateway_that_could_not_be_marked_is_still_told_the_pause(caplog):
    """Цена ошибки: шлюз, открывшийся в паузу, остатка не узнаёт — повтора слова о паузе нет."""
    w, word = _sides.make(), ("qpause", {"l": "a", "until": "", "dur": 5})
    w.answers["pause.opened"] = (word,)
    w.breaks("gw.opened")
    assert w.q.gw_opened(2, "5.0.0") == (word,)
    assert [x[1:3] for x in lines(caplog, "gw_port_failed")] == [("gw_opened", 2)]


def test_a_word_that_is_not_a_message_is_a_line_not_an_exception(caplog):
    w = _sides.make()
    assert w.q.gw_word(1, cast(Any, None)) == ()
    assert [x[1:3] for x in lines(caplog, "gw_port_failed")] == [("gw_word", 1)]


# ── снимок ───────────────────────────────────────────────────────────────────
def test_the_quorum_block_of_a_snapshot_reaches_both_sides(caplog):
    """Цена ошибки: шлюз подтвердил точку, а держатель остаётся неподтверждённым; либо взгляд из снимка потерян."""
    w = _sides.make()
    w.q.snapshot_in(2, snapshot(QUO))
    assert w.calls == [("qk.gw_snap", (2, QUO)), ("gw.snap", (2, QUO))]


@pytest.mark.parametrize("broken, other", [("qk.gw_snap", "gw.snap"), ("gw.snap", "qk.gw_snap")])
def test_one_failing_half_of_a_snapshot_does_not_cancel_the_other(caplog, broken, other):
    """Цена ошибки: сбой памяти взглядов не даёт шлюзу подтвердить точку ключа (и наоборот)."""
    w = _sides.make()
    w.breaks(broken)
    w.q.snapshot_in(1, snapshot(QUO))
    assert w.names(other) == [other]
    said = lines(caplog, "gw_port_failed")
    assert len(said) == 1 and said[0][2] == 1 and "DUMMY" not in caplog.text


def test_a_snapshot_reaches_the_gateway_views_of_the_build(tmp_path, caplog):
    """Цена ошибки: взгляд шлюза из снимка не попадает в карточку, пока шлюз не скажет слово."""
    b = make(tmp_path)
    b.q.snapshot_in(1, snapshot(QUO))
    got = b.built.gw.get("a1")
    assert got is not None and (got.w, got.via) == ("see", "snap")


def test_a_snapshot_without_the_quorum_block_changes_nothing(tmp_path, caplog):
    """Цена ошибки: снимок шлюза прежнего выпуска роняет приём снимков."""
    b = make(tmp_path)
    b.q.snapshot_in(1, snapshot())
    assert b.built.gw.all() == {} and lines(caplog, "gw_port_failed") == []


# ── раздел и сбои тел ────────────────────────────────────────────────────────
def test_sections_answers_what_the_section_body_answered(caplog):
    """Цена ошибки: документ шлюза несёт не тот раздел, что собрало тело."""
    w, section = _sides.make(), object()
    w.answers["sections.of"] = section
    assert w.q.sections(2) is section and w.calls == [("sections.of", (2,))]
    w.answers["sections.of"] = None
    assert w.q.sections(3) is None


@pytest.mark.parametrize("port, broken, call, answer", [
    ("sections", "sections.of", lambda q: q.sections(1), None),
    ("gw_opened", "gw.opened", lambda q: q.gw_opened(1, "5.0.0"), ()),
    ("gw_opened", "pause.opened", lambda q: q.gw_opened(1, "5.0.0"), ()),
    ("gw_word", "gw.word", lambda q: q.gw_word(1, view_msg()), ()),
    ("gw_closed", "gw.closed", lambda q: q.gw_closed(1), None),
])
def test_a_failing_port_body_is_a_line_not_an_exception(caplog, port, broken, call, answer):
    """Цена ошибки: сбой кворума роняет канал слота — шлюз остаётся без документа и без сессии."""
    w = _sides.make()
    w.breaks(broken)
    assert call(w.q) == answer
    said = lines(caplog, "gw_port_failed")
    assert len(said) == 1 and said[0][1:3] == (port, 1)
    assert "DUMMY" not in caplog.text
