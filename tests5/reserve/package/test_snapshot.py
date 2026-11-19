"""Снимок журнала и журнал: просьба о снимке (`snap_need`), снимок в пути (`in_flight`), принятый снимок второй
стороны — событием журналу (`word:pkg` с `KeepSnap`), а не чисткой его хранилища подпакетом.

Цена ошибки: просьба о снимке со сбросом, потерянная до отправки, — вторая сторона накладывает новый снимок на
хранилище с чужими событиями и применяет их поверх; снимок «не в пути», пока копия базы снимается, — журнал
сворачивает пачки счётчиков, учтённые снимком, и трафик удваивается или теряется; подпакет, чистящий хранилище
журнала сам, — отметка принятого у журнала расходится с файлами, и следующий снимок снимает не то.
"""
from __future__ import annotations

from awgbot.agent.reserve.journal.model import KeepSnap
from awgbot.agent.reserve.journal.store.model import JrnEvent
from awgbot.agent.reserve.package.model import BATCH_S, SENDING_STALE_S, PkgBuilt
from awgbot.agent.wire.pair.words import PkgBad, PkgOk
from tests5.reserve.package import _make as M

K_JRN = b"\xab" * 32                                     # ключ записей журнала пары — заглушка


def shipped(rig: M.Rig) -> PkgBuilt:
    built = rig.package.build(force=True)
    assert isinstance(built, PkgBuilt) and rig.package.send() is True
    return built


def confirmed(rig: M.Rig) -> PkgBuilt:
    built = shipped(rig)
    rig.package.word_in(PkgOk(gen=built.gen, fp=built.fp))
    return built


def keeps(rig: M.Rig) -> list[KeepSnap]:
    return [e.body for m, e in rig.sent_events if m == "jrn_meta" and e.kind == "word:pkg"]


# ── просьба журнала о снимке ─────────────────────────────────────────────────

def test_a_snapshot_request_makes_the_package_due_after_the_batch(aj):
    confirmed(aj)
    aj.package.snap_need(False)
    aj.clock.shift(seconds=BATCH_S - 1)
    assert aj.package.due() is False, "снимок по просьбе журнала раньше пачки"
    aj.clock.shift(seconds=2)
    assert aj.package.due() is True, "журнал попросил снимок, а пакет не собирается"


def test_a_reset_request_rides_the_next_snapshot_and_ends_with_its_confirmation(aj):
    first = confirmed(aj)
    assert first.jrn is not None and first.jrn.reset is True, "первый снимок линии без сброса"
    plain = confirmed(aj)
    assert plain.jrn is not None and plain.jrn.reset is False, "снимок той же линии и того же `K` со сбросом"
    aj.package.snap_need(True)
    asked = shipped(aj)
    assert asked.jrn is not None and asked.jrn.reset is True, "журнал просил сброс, а снимок без него"
    again = shipped(aj)                                   # ответа ещё нет — просьба держится
    assert again.jrn is not None and again.jrn.reset is True, "просьба о сбросе снята без подтверждения"
    aj.package.word_in(PkgOk(gen=again.gen, fp=again.fp))
    after = confirmed(aj)
    assert after.jrn is not None and after.jrn.reset is False, "сброс тянется и после подтверждённого снимка"


def test_a_reset_asked_after_the_build_is_not_taken_by_its_confirmation(aj):
    confirmed(aj)
    built = shipped(aj)
    aj.clock.shift(seconds=1)
    aj.package.snap_need(True)                            # просьба после сборки: в этом снимке её нет
    aj.package.word_in(PkgOk(gen=built.gen, fp=built.fp))
    nxt = confirmed(aj)
    assert nxt.jrn is not None and nxt.jrn.reset is True, "подтверждение снимка без сброса сняло просьбу о сбросе"


def test_the_replica_for_the_guest_carries_the_requested_reset(aj):
    confirmed(aj)
    aj.package.snap_need(True)
    _raw, marks = aj.package.replica(marks=True)
    assert marks is not None and marks.reset is True


# ── снимок в пути ────────────────────────────────────────────────────────────

def test_nothing_in_flight_without_a_snapshot(a, aj):
    assert aj.package.in_flight() is None
    shipped(a)
    assert a.package.in_flight() is None, "пакет без журнала назван снимком в пути"


def test_a_snapshot_is_in_flight_until_its_answer(aj):
    built = shipped(aj)
    assert aj.package.in_flight() == built.gen, "снимок ушёл, а журналу сказано «не в пути»"
    aj.package.word_in(PkgOk(gen=built.gen, fp=built.fp))
    assert aj.package.in_flight() is None, "подтверждённый снимок всё ещё «в пути»"


def test_a_rejected_or_unsent_snapshot_is_no_longer_in_flight(aj):
    built = shipped(aj)
    aj.package.word_in(PkgBad(gen=built.gen, code="store"))
    assert aj.package.in_flight() is None, "отвергнутый снимок всё ещё «в пути»"
    aj.package.build(force=True)
    aj.up = False
    aj.package.send()
    assert aj.package.in_flight() is None, "неушедший снимок «в пути»"


def test_a_snapshot_without_an_answer_stops_being_in_flight_after_the_stale_term(aj):
    shipped(aj)
    aj.clock.shift(seconds=SENDING_STALE_S + 1)
    assert aj.package.in_flight() is None, "снимок без ответа «в пути» дольше срока несостоявшейся отправки"


def test_the_snapshot_is_in_flight_already_while_the_copy_is_taken(aj):
    seen: list[object] = []
    copy_to = aj.kernel.copy_to

    def watching(path: object) -> None:
        seen.append(aj.package.in_flight())
        copy_to(path)
    aj.kernel.copy_to = watching                          # type: ignore[method-assign]
    built = shipped(aj)
    assert seen and seen[0] == built.gen, "пока снимается копия базы, журналу сказано «снимка в пути нет»"


def test_a_snapshot_not_built_is_not_in_flight(aj):
    confirmed(aj)
    assert aj.package.build() is None                     # вне базы ничего не менялось
    assert aj.package.in_flight() is None


# ── принятый снимок второй стороны ───────────────────────────────────────────

def test_the_first_snapshot_tells_the_journal_with_a_reset_and_leaves_its_store_alone(tmp_path):
    a = M.make(tmp_path, "a", journal=True)
    b = M.make(tmp_path, "b")
    seg = b.journal.segments()
    seg.append_events([b.journal.records().seal_event(K_JRN, "0a1b2c3d4e5f6a7b", JrnEvent(
        i=i, e=1, t="toy_dec", op="U", k='{"id": %d}' % i, c='{"name": "x"}', at="2026-11-19T10:00:00+03:00"))
        for i in (1, 2)])
    assert seg.last() == (1, 2)
    built = shipped(a)
    assert M.deliver(a, b) == PkgOk(gen=built.gen, fp=built.fp)
    got = keeps(b)
    assert len(got) == 1, "журналу второй стороны не сказано о принятом снимке ровно один раз"
    k = got[0]
    assert (k.line, k.e, k.snap_i, k.cb, k.reset) == (built.jrn.line, built.jrn.e, built.jrn.i, built.jrn.cb, True)
    assert k.at is not None
    assert b.journal.segments().last() == (1, 2), "подпакет сам почистил хранилище журнала второй стороны"


def test_the_next_snapshot_of_the_same_line_is_not_a_reset_unless_asked(tmp_path):
    a = M.make(tmp_path, "a", journal=True)
    b = M.make(tmp_path, "b")
    one = shipped(a)
    a.package.word_in(M.deliver(a, b))
    two = shipped(a)
    a.package.word_in(M.deliver(a, b))
    assert [k.reset for k in keeps(b)] == [True, False], "снимок той же линии сбросил хранилище"
    assert keeps(b)[1].snap_i == two.jrn.i and two.jrn.i >= one.jrn.i
    a.package.snap_need(True)
    shipped(a)
    M.deliver(a, b)
    assert keeps(b)[2].reset is True, "сброс основы не дошёл до журнала второй стороны"


def test_a_plain_package_after_a_snapshot_tells_the_journal_its_store_is_not_needed(tmp_path):
    a = M.make(tmp_path, "a", journal=True)
    b = M.make(tmp_path, "b")
    shipped(a)
    a.package.word_in(M.deliver(a, b))
    a.journal.capture_put(False)
    a.rebuild()
    shipped(a)
    M.deliver(a, b)
    last = keeps(b)[-1]
    assert (last.line, last.reset) == ("", True), "основа ушла без журнала, а журналу второй стороны не сказано"


def test_plain_packages_tell_the_journal_nothing(a, b):
    shipped(a)
    M.deliver(a, b)
    a.package.mark()
    shipped(a)
    M.deliver(a, b)
    assert keeps(b) == [], "пакет без журнала без прежнего снимка — событие журналу"


def test_dropping_the_received_package_drops_the_store_of_its_journal_too(tmp_path):
    a = M.make(tmp_path, "a", journal=True)
    b = M.make(tmp_path, "b")
    b.journal.segments().append_events([b.journal.records().seal_event(K_JRN, "0a1b2c3d4e5f6a7b", JrnEvent(
        i=1, e=1, t="toy_dec", op="U", k='{"id": 1}', c='{"name": "x"}', at="2026-11-19T10:00:00+03:00"))])
    shipped(a)
    M.deliver(a, b)
    b.package.in_drop()
    assert b.journal.segments().last() == (0, 0), "пакет бывшей пары снят, а хранилище её журнала осталось"
