"""Слова кворума через `ServerQuorum`: канал пары по таблице сборки, сбой входа стороны, слова своих шлюзов."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import (AwgOpt, ProbeParams, QKeys, QKeysOk, QMem, QMemOk, QPause, QProbe, QState,
                                            QTakeOk, QView)
from tests5.reserve.qbuild import _sides
from tests5.reserve.qbuild._make import codes, lines, make, watched
from tests5.reserve.qprobe._make import ROW_HOST, key

KINDS = ("qmem_ok", "qstate", "qkeys_ok", "qprobe")


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def params() -> ProbeParams:
    """Зонд второго сервера к ответчику линии `b`: хост — из строки пары."""
    return ProbeParams(addr=qaddrs.node_addr("b", "a"), priv=key(1), opts=(AwgOpt("Jc", "4"),), peer_pub=key(2),
                       psk=key(3), allowed=qaddrs.responder_addr("b"), endpoint=f"{ROW_HOST}:443")


def word_of(bench: Any, kind: str, *, mine: bool) -> Any:
    """Слово вида `kind`: `mine` — то, которое берёт сторона лидера линии `a`; иначе — то, которое она оставляет."""
    line: Any = "a" if mine else "b"
    if kind == "qmem_ok":
        return QMemOk(line, 1)
    if kind == "qstate":
        return QState(line, bench.rig.jrn.epoch, "peer", "holder")
    if kind == "qkeys_ok":
        return bench.ok_word() if mine else QKeysOk(l="b", m_gen=1, c_gen=1, mf="ab" * 8)
    other: Any = "b" if mine else "a"                    # зонд несёт вторая сторона: её линия — моя сторона зондов
    return QProbe(l=other, g=1, probe=params())


def spy(bench: Any, kind: type, answer: bool = True) -> list[Any]:
    seen: list[Any] = []

    def take(word: Any) -> bool:
        seen.append(word)
        return answer
    bench.built.routes.on(kind, take)
    return seen


def gw_spy(bench: Any, kind: type, answer: bool = True) -> list[Any]:
    seen: list[Any] = []

    def take(slot: int, word: Any) -> bool:
        seen.append((slot, word))
        return answer
    bench.built.routes.on_gw(kind, take)
    return seen


def view(l: str = "a", w: str = "see", t: str = "h") -> QView:
    args: Any = dict(l=l, g=1, w=w, since="", e=1, t=t)
    return QView(**args)


def msg(word: Any, **extra: Any) -> Message:
    kind: Any = word.KIND
    return Message(kind, {**words.encode(word), **extra})


# ── канал пары: таблица сборки ───────────────────────────────────────────────
@pytest.mark.parametrize("kind", KINDS)
def test_a_word_for_the_leader_side_is_taken_by_it(tmp_path, caplog, kind):
    """Цена ошибки: слово своей линии уходит ещё и стороне кандидата — исполнено дважды."""
    b = make(tmp_path)
    b.q.tick()
    word = word_of(b, kind, mine=True)
    seen = spy(b, type(word))
    b.q.word_in(word)
    assert seen == [], "обработчик, названный после стороны, слова не видит"
    assert lines(caplog, "qword_unrouted") == []


def test_a_confirmed_composition_and_a_probe_reach_their_sides(tmp_path, caplog):
    """Цена ошибки: слово «взято», но до стороны не дошло — состав не подтверждён, зонда нет."""
    b = make(tmp_path)
    b.q.tick()
    assert b.q.pending()
    b.q.word_in(word_of(b, "qmem_ok", mine=True))
    assert not b.q.pending()
    b.q.word_in(word_of(b, "qprobe", mine=True))
    assert "qprobe_in" in codes(caplog)


@pytest.mark.parametrize("answer, said", [(True, 0), (False, 1)])
@pytest.mark.parametrize("kind", [k for k in KINDS if k != "qstate"])   # `qstate` её линии берёт кандидат её линии
def test_a_word_the_leader_side_left_goes_to_the_next_handler(tmp_path, caplog, kind, answer, said):
    """Цена ошибки: слова о линии второй стороны пропадают у стороны лидера — кандидат их не получает."""
    b = make(tmp_path)
    b.q.tick()
    word = word_of(b, kind, mine=False)
    seen = spy(b, type(word), answer)
    b.q.word_in(word)
    assert seen == [word]
    assert lines(caplog, "qword_unrouted") == [("qword_unrouted", kind)] * said


@pytest.mark.parametrize("word", [
    QMem(l="a", g=1, members=("a", "b")),
    QKeys(l="a", m_gen=1, x=1, c_gen=1, cy="ab" * 16, cbox="cd" * 20, mf="ab" * 8),
    QView(l="b", g=1, w="see", since="", e=1),
    QPause(l="a", until="", dur=0),
], ids=lambda w: w.KIND)
def test_a_word_about_a_line_no_side_answers_for_is_a_line(tmp_path, caplog, word):
    """Цена ошибки: слово второй стороны не о той линии роняет сессию канала пары вместо строки журнала."""
    b = make(tmp_path)
    b.q.word_in(word)
    assert lines(caplog, "qword_unrouted") == [("qword_unrouted", word.KIND)]


def test_a_handler_registered_later_gets_the_candidate_word(tmp_path, caplog):
    """Цена ошибки: обработчик, названный после сборки, не получает слово, которое стороны не взяли."""
    b = make(tmp_path)
    word = QMem(l="a", g=1, members=("a", "b"))
    seen = spy(b, QMem)
    b.q.word_in(word)
    assert seen == [word] and lines(caplog, "qword_unrouted") == []


# ── канал пары: сбой входа стороны ───────────────────────────────────────────
@pytest.mark.parametrize("broken, word", [
    ("lead.word_in", QMemOk("a", 1)),
    ("lead.word_in", QState("a", 1, "peer", "holder")),
    ("qk.ok_in", QKeysOk(l="a", m_gen=1, c_gen=1, mf="ab" * 8)),
    ("probes.qprobe_in", QProbe(l="b", g=1, probe=params())),
], ids=lambda v: getattr(v, "KIND", v))
def test_a_failing_side_passes_its_error_to_the_session(caplog, broken, word):
    """Цена ошибки: сбой стороны проглочен — сессия подтверждает слово, которое никто не исполнил."""
    w = _sides.make()
    later: list[Any] = []
    w.routes.on(type(word), lambda x: later.append(x) or True)
    w.breaks(broken)
    with pytest.raises(RuntimeError):
        w.q.word_in(word)
    assert w.args(broken) == [(word,)] and later == []
    assert lines(caplog, "qword_unrouted") == []


def test_each_side_gets_its_own_kind_of_word(caplog):
    """Цена ошибки: подтверждение ключа уходит стороне лидера, подтверждение состава — стороне ключей."""
    w = _sides.make()
    sent = [QMemOk("a", 1), QState("a", 1, "peer", "holder"), QKeysOk(l="a", m_gen=1, c_gen=1, mf="ab" * 8),
            QProbe(l="b", g=1, probe=params())]
    for word in sent:
        w.q.word_in(word)
    assert w.names() == ["lead.word_in", "lead.word_in", "qk.ok_in", "probes.qprobe_in"]
    assert [args[0] for _, args in w.calls] == sent


# ── слова своих шлюзов ───────────────────────────────────────────────────────
def test_a_gateway_view_of_the_server_is_remembered_and_stops_there(tmp_path, caplog):
    """Цена ошибки: карточка не знает взгляда шлюза, а счёт кандидата получает взгляд о сервере линии."""
    b = make(tmp_path)
    seen = gw_spy(b, QView)
    assert b.q.gw_word(1, msg(view())) == ()
    got = b.built.gw.get("a1")
    assert got is not None and (got.w, got.via) == ("see", "link")
    assert seen == [] and lines(caplog, "gwword_unrouted") == []


def test_a_gateway_word_with_a_field_the_server_does_not_know_is_still_heard(tmp_path, caplog):
    """Цена ошибки: шлюз более нового выпуска теряет голос из-за незнакомого поля."""
    b = make(tmp_path)
    assert b.q.gw_word(1, msg(view(), zz=1)) == ()
    assert b.built.gw.get("a1") is not None and lines(caplog, "gwword_form") == []


def test_a_gateway_view_of_the_clone_is_remembered_and_goes_on(tmp_path, caplog):
    """Цена ошибки: взгляд о клоне оседает у стороны лидера — кандидат не видит голосов своих шлюзов."""
    b = make(tmp_path)
    word = view(t="r")
    assert b.q.gw_word(1, msg(word)) == ()
    assert b.built.gw.get("a1", "r") is not None and b.built.gw.get("a1") is None
    assert lines(caplog, "gwword_unrouted") == [], "после стороны лидера слово взял кандидат своей линии"
    seen = gw_spy(b, QView)
    b.q.gw_word(2, msg(word))
    assert seen == [], "обработчик, названный после сборки, взятого слова не видит"


def test_a_gateway_view_of_another_line_is_not_remembered(tmp_path, caplog):
    """Цена ошибки: шлюз чужой линии голосует в карточке этой."""
    b = make(tmp_path)
    assert b.q.gw_word(1, msg(view(l="b"))) == ()
    assert b.built.gw.all() == {}
    assert lines(caplog, "gwword_unrouted") == [("gwword_unrouted", 1, "qview")]


def test_a_gateway_word_out_of_shape_is_a_line_and_no_memory(tmp_path, caplog):
    """Цена ошибки: слово без взгляда запомнено как взгляд."""
    b = make(tmp_path)
    body = {k: v for k, v in words.encode(view()).items() if k != "w"}
    kind: Any = "qview"
    assert b.q.gw_word(1, Message(kind, body)) == ()
    assert b.built.gw.all() == {}
    assert lines(caplog, "gwword_form") == [("gwword_form", 1, "qview", "missing", "w")]


def test_a_gateway_word_nobody_handles_and_a_kind_out_of_the_dictionary(tmp_path, caplog):
    """Цена ошибки: ответ шлюза кандидату или слово нового выпуска рвёт сессию шлюза."""
    b = make(tmp_path)
    assert b.q.gw_word(2, msg(QTakeOk("b", 1, 1))) == ()     # ответ о чужой линии не берёт ни одна сторона
    assert lines(caplog, "gwword_unrouted") == [("gwword_unrouted", 2, "qtake_ok")]
    kind: Any = "qhello"
    assert b.q.gw_word(2, Message(kind, {})) == ()
    assert lines(caplog, "gwword_kind") == [("gwword_kind", 2, "qhello")]


def test_a_failing_gateway_handler_does_not_break_the_gateway_session(tmp_path, caplog):
    """Цена ошибки: сбой обработчика слова рвёт сессию шлюза — канал слота падает из-за кворума."""
    b = make(tmp_path, start=False)
    routes = Routes()

    def boom(slot: int, word: Any) -> bool:
        raise RuntimeError("DUMMY")
    routes.on_gw(QTakeOk, boom)                          # до сборки: её обработчики встают следом
    b.restart(routes=routes)
    assert b.q.gw_word(2, msg(QTakeOk("a", 1, 1))) == ()
    said = lines(caplog, "gw_port_failed")
    assert len(said) == 1 and said[0][1:3] == ("gw_word", 2)
    assert "DUMMY" not in caplog.text and lines(caplog, "gwword_unrouted") == []
