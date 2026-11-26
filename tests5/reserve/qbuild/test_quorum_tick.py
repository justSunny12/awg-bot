"""Такты, долгая задача, исполнитель и чтения `ServerQuorum` над подставными сторонами."""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.reserve.quorum.model import QKeysDrop
from tests5.kit import FakeClock
from tests5.reserve.qbuild._sides import make
from tests5.reserve.qbuild._units import LOGGER, lines

NEW = ["qk.session_new", "probes.session_new"]
FULL = ["lead.tick", "engine.view", *NEW, "qk.tick", "probes.tick", "cand.tick", "host.tick", "qback.tick"]


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


# ── такт: порядок и сбои шагов ───────────────────────────────────────────────
def test_one_tick_calls_the_sides_in_order(caplog):
    """Цена ошибки: ключи говорятся по составу прошлого такта, зонды — по ключам прошлого."""
    w = make()
    w.q.tick()
    assert w.names() == FULL and lines(caplog, "tick_failed") == []


@pytest.mark.parametrize("broken, step, missing", [
    ("lead.tick", "lead", []),
    ("engine.view", "session", NEW),
    ("qk.session_new", "session", []),
    ("probes.session_new", "session", []),
    ("qk.tick", "keys", []),
    ("probes.tick", "probes", []),
    ("cand.tick", "cand", []),
    ("host.tick", "host", []),
    ("qback.tick", "qback", []),
])
def test_a_failing_step_does_not_stop_the_tick(caplog, broken, step, missing):
    """Цена ошибки: сбой одной стороны останавливает кворум целиком — состав, ключи и зонды стоят."""
    w = make()
    w.breaks(broken)
    w.q.tick()
    assert w.names() == [name for name in FULL if name not in missing], "вызов пишется до исхода: шаги прошли все"
    said = lines(caplog, "tick_failed")
    assert len(said) == 1 and said[0][1] == step
    assert "DUMMY" not in caplog.text, "текста исключения в журнале нет"


def test_both_sides_failing_on_a_new_session_is_one_line(caplog):
    """Цена ошибки: один сбой шага пишется дважды за такт."""
    w = make()
    w.breaks(*NEW)
    w.q.tick()
    assert w.names() == FULL and len(lines(caplog, "tick_failed")) == 1


# ── смена сессии канала пары ─────────────────────────────────────────────────
def test_a_session_opened_anew_is_told_to_both_sides_once(caplog):
    """Цена ошибки: после разрыва слова ключей и зондов не уходят заново — вторая сторона остаётся без точки."""
    clock = FakeClock()
    first = clock.moment()
    clock.shift(seconds=60)
    second = clock.moment()
    w = make()
    w.sess(up=True, since=first)

    def renewed() -> list[str]:
        w.mark()
        w.q.tick()
        return w.names(*NEW)

    assert renewed() == NEW, "первый такт процесса при открытой сессии"
    assert renewed() == [], "та же сессия"
    w.sess(since=second)
    assert renewed() == NEW, "сессия сменилась между тактами"
    w.sess(up=False)
    assert renewed() == []
    w.sess(up=True)
    assert renewed() == NEW, "закрылась и открылась с прежним моментом"
    assert renewed() == []


def test_a_session_down_from_the_first_tick_renews_nothing_until_it_opens(caplog):
    """Цена ошибки: слова «сказано заново» копятся при закрытой сессии и не уходят при открытой."""
    w = make()
    w.sess(up=False)
    w.q.tick()
    w.q.tick()
    assert w.names(*NEW) == []
    w.sess(up=True)
    w.q.tick()
    assert w.names(*NEW) == NEW


def test_a_session_nobody_could_read_is_asked_again_next_tick(caplog):
    """Цена ошибки: такт, не узнавший сессию, считает её виденной — слова заново не уходят."""
    w = make()
    w.breaks("engine.view")
    w.q.tick()
    w.mends("engine.view")
    w.q.tick()
    assert w.names(*NEW) == NEW


# ── такт пробы и долгая задача ───────────────────────────────────────────────
def test_the_probe_tick_hands_the_wanted_interfaces_to_the_voters(caplog):
    """Цена ошибки: свои голосующие не знают, какие интерфейсы зондов стоят, и не голосуют."""
    w = make()
    want = {"quob-h": object()}
    w.answers["probes.apply"] = want
    w.q.probe_tick()
    assert w.names() == ["probes.apply", "voters.probe_tick"]
    assert w.args("voters.probe_tick") == [(want,)]
    assert w.args("voters.probe_tick")[0][0] is want


def test_wanted_interfaces_nobody_could_tell_leave_the_voters_alone(caplog):
    """Цена ошибки: «не узнать» понято как «интерфейсов нет» — голосующие сняты."""
    w = make()
    w.breaks("probes.apply")
    w.q.probe_tick()
    assert w.names() == ["probes.apply"]
    assert len(lines(caplog, "probe_apply_failed")) == 1 and "DUMMY" not in caplog.text


def test_failing_voters_do_not_break_the_probe_tick(caplog):
    """Цена ошибки: сбой своих голосующих роняет такт планировщика."""
    w = make()
    w.breaks("voters.probe_tick")
    w.q.probe_tick()
    assert len(lines(caplog, "probe_voters_failed")) == 1 and lines(caplog, "probe_apply_failed") == []


def test_the_long_task_runs_the_sockets_with_the_same_stop(caplog):
    """Цена ошибки: долгая задача не слышит остановку — служба не выключается."""
    w, stop = make(), threading.Event()
    w.q.run(stop)
    assert w.names() == ["task.run"] and w.args("task.run")[0][0] is stop


# ── исполнитель и чтения ─────────────────────────────────────────────────────
def test_execute_answers_what_the_key_side_answered(caplog):
    """Цена ошибки: прямой вызов исполнителя и вызов движка дают разные исходы."""
    w, op, done = make(), QKeysDrop(), object()
    w.answers["qk.execute"] = done
    assert w.q.execute(op, "quorum_lead:e1:1:0") is done
    assert w.args("qk.execute") == [(op, "quorum_lead:e1:1:0")]


@pytest.mark.parametrize("read, source", [("st_part", "lead.st_part"), ("off", "lead.off"),
                                          ("pending", "lead.pending"), ("keys", "qk.info"), ("mine", "card.mine")])
def test_reads_answer_what_the_sides_answered(caplog, read, source):
    """Цена ошибки: экран показывает не то, что знает сторона."""
    w, value = make(), object()
    w.answers[source] = value
    assert getattr(w.q, read)() is value and w.names() == [source]
    w.answers[source] = None
    assert getattr(w.q, read)() is None
