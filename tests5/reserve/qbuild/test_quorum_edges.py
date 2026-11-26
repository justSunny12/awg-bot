"""Края `ServerQuorum`: чужое исключение в порту слов шлюза, отметка сессии после сбоев, сбой стороны при удалении пары."""
from __future__ import annotations

from typing import Any, Iterator

import pytest

from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QMem, QTakeOk, QView
from tests5.kit import FakeClock
from tests5.reserve.qbuild import _sides
from tests5.reserve.qbuild._make import PROBES_KEY, QKEYS_KEY, lines, make, watched

NEW = ["qk.session_new", "probes.session_new"]


@pytest.fixture(autouse=True)
def _watched(caplog: Any) -> Iterator[None]:
    yield from watched(caplog)


def msg(word: Any) -> Message:
    kind: Any = word.KIND
    body: Any = words.encode(word)
    return Message(kind, body)


# ── порт слов шлюза ──────────────────────────────────────────────────────────
def test_a_key_error_of_a_gateway_handler_is_a_port_failure_not_an_unknown_kind(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: сбой стороны записан как «слово вне словаря» — причину ищут в шлюзе, а не в сервере."""
    b = make(tmp_path, start=False)
    routes = Routes()

    def boom(slot: int, word: Any) -> bool:
        raise KeyError("DUMMY")
    routes.on_gw(QTakeOk, boom)                          # до сборки: её обработчики встают следом
    b.restart(routes=routes)
    assert b.q.gw_word(2, msg(QTakeOk("a", 1, 1))) == ()
    said = lines(caplog, "gw_port_failed")
    assert len(said) == 1 and said[0][1:3] == ("gw_word", 2)
    assert lines(caplog, "gwword_kind") == [] and lines(caplog, "gwword_unrouted") == []
    assert "DUMMY" not in caplog.text


def test_an_unexpected_error_of_the_word_parser_is_a_port_failure(tmp_path: Any, caplog: Any, monkeypatch: Any) -> None:
    """Цена ошибки: сбой разбора слова рвёт сессию шлюза, а его текст (в нём может быть тело слова) идёт в журнал."""
    b = make(tmp_path)

    def bad(*args: Any, **kw: Any) -> Any:
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(words, "decode", bad)
    assert b.q.gw_word(1, msg(QView(l="a", g=1, w="see", since="", e=1))) == ()
    said = lines(caplog, "gw_port_failed")
    assert len(said) == 1 and said[0][1:3] == ("gw_word", 1)
    assert lines(caplog, "gwword_kind") == [] and lines(caplog, "gwword_form") == []
    assert b.built.gw.all() == {} and "DUMMY" not in caplog.text


# ── слова канала пары ────────────────────────────────────────────────────────
def test_the_error_of_a_handler_leaves_word_in_as_the_same_object(caplog: Any) -> None:
    """Цена ошибки: сессия пишет в журнал обёртку вместо отказа стороны — код отказа потерян."""
    w, failure = _sides.make(), ValueError("DUMMY")

    def boom(word: Any) -> bool:
        raise failure
    w.routes.on(QMem, boom)
    with pytest.raises(ValueError) as caught:
        w.q.word_in(QMem(l="b", g=1, members=("a", "b")))
    assert caught.value is failure


# ── отметка сессии ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("broken", NEW)
def test_a_failed_renewal_is_not_repeated_on_the_next_tick(caplog: Any, broken: Any) -> None:
    """Цена ошибки: сторона, чей вход отказывает, сбрасывает сказанное каждым тактом — слова идут без срока повтора."""
    w = _sides.make()
    w.breaks(broken)
    w.q.tick()
    assert w.names(*NEW) == NEW and len(lines(caplog, "tick_failed")) == 1
    w.mends(broken)
    w.mark()
    w.q.tick()
    assert w.names(*NEW) == [], "сессия отмечена виденной и при сбое стороны"
    assert len(lines(caplog, "tick_failed")) == 1


def test_a_session_nobody_could_read_keeps_the_previous_mark(caplog: Any) -> None:
    """Цена ошибки: один сбой чтения проекции — и слова ключей и зондов говорятся заново при той же сессии."""
    clock = FakeClock()
    first = clock.moment()
    clock.shift(seconds=60)
    second = clock.moment()
    w = _sides.make()
    w.sess(up=True, since=first)
    w.q.tick()
    w.breaks("engine.view")
    w.q.tick()
    w.mends("engine.view")
    w.mark()
    w.q.tick()
    assert w.names(*NEW) == [], "сессия та же: прежняя отметка цела"
    w.sess(since=second)
    w.mark()
    w.q.tick()
    assert w.names(*NEW) == NEW


# ── такт пробы ───────────────────────────────────────────────────────────────
def test_failing_voters_leave_no_error_text_in_the_journal(caplog: Any) -> None:
    """Цена ошибки: текст отказа своих голосующих (в нём параметры зонда) уходит в журнал."""
    w = _sides.make()
    w.breaks("voters.probe_tick")
    w.q.probe_tick()
    assert len(lines(caplog, "probe_voters_failed")) == 1 and "DUMMY" not in caplog.text


# ── удаление пары ────────────────────────────────────────────────────────────
def test_a_failing_probe_side_stops_the_removal_before_the_memory(caplog: Any) -> None:
    """Цена ошибки: отказ стороны зондов проглочен — пара удалена, а запись зондов прежней пары осталась."""
    w = _sides.make()
    w.breaks("probes.unpaired")
    with pytest.raises(RuntimeError):
        w.q.unpaired(object())
    assert w.names() == ["qk.unpaired", "probes.unpaired"], "память взглядов, паузы и карточки не тронута"


def test_a_removal_a_side_refused_keeps_the_records_and_the_memory(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: удаление пары сорвалось, а взгляды шлюзов и пауза живой пары уже стёрты."""
    b = make(tmp_path).enable().confirm()
    b.q.gw_word(1, msg(QView(l="a", g=1, w="see", since="", e=1)))
    b.q.pause(60)
    before = (b.raw(QKEYS_KEY), b.raw(PROBES_KEY))
    assert all(before) and b.built.gw.all() and b.q.gw_opened(1, "5.0.0")

    def boom() -> None:
        raise RuntimeError("DUMMY")
    b.built.probes.unpaired = boom
    with pytest.raises(RuntimeError):
        b.base.committed(b.q.unpaired)
    assert (b.raw(QKEYS_KEY), b.raw(PROBES_KEY)) == before, "запись ключа ушла бы с транзакцией — она откатилась"
    assert b.built.gw.all() and b.q.gw_opened(1, "5.0.0"), "память тел цела"
