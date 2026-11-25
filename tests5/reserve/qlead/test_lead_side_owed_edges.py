"""Сторона лидера кворума: края должного шага — снятие без единого прошедшего события, ответ ответчика при долге,
шаг, чьё событие ещё в пути.

Цена ошибки: шаг, взятый до ухода либо при прежнем составе, после починки огораживает сервер, которому лишаться
нечего; ответ при должном возврате теряет счёт голосов; шаг в пути даёт второе событие из потока оборота.
"""
from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from awgbot.agent.reserve.quorum.lead_table import TL
from awgbot.agent.wire.quorum.words import QMemOk

from ._make import FENCED, T, make
from .test_lead_side_owed import broken, mend, owed_fence, owed_unfence

GATE_S = 20.0                            # предел ожидания события теста: зависший тест падает, а не висит


def test_a_leaving_cut_short_drops_an_owed_fence(tmp_path):
    """Посреди ухода события такта нет, и снять долг может только сверка. Цена ошибки: сервер, оставшийся дома,
    огорожен шагом, взятым до ухода, вместо срока лишения от возврата."""
    rig = owed_fence(tmp_path, "send")
    rig.put("out", state="handing")
    mend(rig)
    rig.side.tick()
    assert rig.side.wait_s() is None and rig.told(FENCED) == []
    rig.put("out", state="home")
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles == [] and "T28" not in rig.rules()
    assert rig.side.role() == "lead" and rig.side.wait_s() == T.down_s, "срок лишения — от возврата"


def test_voters_back_under_the_same_refusal_owe_nothing(tmp_path):
    """Голосующих стало меньше двух и снова больше, а событие всё не проходит. Цена ошибки: долг прежнего состава
    пережил единственного голосующего и после починки огораживает сервер без срока лишения."""
    rig = owed_fence(tmp_path, "send")
    rig.gateways()
    rig.qk = None
    with pytest.raises(RuntimeError):
        rig.side.tick()
    mine = rig.data().mine
    assert mine is not None and rig.side.word_in(QMemOk(mine.l, mine.g))
    assert rig.side.role() == "lead" and rig.side.wait_s() is None
    rig.gateways(1, 2)
    rig.poly()
    with pytest.raises(RuntimeError):
        rig.side.tick()
    mine = rig.data().mine
    assert mine is not None and rig.side.word_in(QMemOk(mine.l, mine.g))
    assert rig.voters() == ("b", "a1", "a2")
    assert rig.side.role() == "lead" and rig.side.wait_s() == T.down_s, "срок — от снятия ограждения, не ноль"
    mend(rig)
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles == [] and rig.told(FENCED) == []


def test_a_journal_fenced_for_its_own_reason_drops_an_owed_start_fence(tmp_path):
    """Цена ошибки: ограждение старта держит нулевой срок, пока журнал огорожен своей причиной, — оборот шлёт
    событие каждым шагом вместо такта."""
    rig = make(tmp_path).up()
    broken(rig, "send")
    with pytest.raises(RuntimeError):
        rig.side.tick()
    assert rig.side.wait_s() == 0
    rig.put("jrn_meta", role="fenced", fence=("code",))
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.role() == "fenced" and rig.side.wait_s() is None
    mend(rig)
    rig.side.due()
    assert rig.roles == [] and "T26" not in rig.rules(), "срока нет — оборот события не шлёт"


def test_an_owed_unfence_changes_only_the_role_of_the_reply(tmp_path):
    """Цена ошибки: при должном возврате ответ голосующему теряет счёт «да» либо справку ответчика."""
    rig = owed_unfence(tmp_path)
    owed = rig.see("b")[0]
    mend(rig)
    rig.side.due()
    after = rig.see("b")[0]
    assert owed is not None and after is not None
    assert owed.r == "fenced" and after.r == "lead"
    assert replace(owed, r="lead", s=after.s) == after
    assert (owed.y, owed.v) == (3, 3) and owed.i.hs == 2 and owed.i.flow


def test_a_step_in_flight_shows_a_zero_term_and_gives_no_second_event(tmp_path):
    """Между телом события и его исходом срок из потока оборота — ноль, а вход оборота стоит за замком входов.
    Цена ошибки: шаг, чьё событие ещё идёт, оборот повторяет вторым событием."""
    rig = make(tmp_path).lead()
    rig.shift(T.yes_window_s)
    rig.side.due()
    rig.shift(T.down_s)
    send = rig.engine.send
    gate, inside = threading.Event(), threading.Event()
    steps: list[str] = []
    failed: list[BaseException] = []

    def slow(machine, event, *, cur=None):
        if event.kind == TL:
            steps.append(event.body.step)
            if len(steps) == 1:
                inside.set()
                if not gate.wait(GATE_S):
                    raise TimeoutError("DUMMY")
        return send(machine, event, cur=cur)

    def due():
        try:
            rig.side.due()
        except BaseException as e:           # noqa: BLE001 — исход потока сверяет тест
            failed.append(e)

    rig.engine.send = slow
    first = threading.Thread(target=due)
    first.start()
    assert inside.wait(GATE_S), "событие шага не дошло до движка"
    assert rig.side.wait_s() == 0, "срок читается мимо замка входов"
    second = threading.Thread(target=due)
    second.start()
    gate.set()
    first.join(GATE_S)
    second.join(GATE_S)
    assert not first.is_alive() and not second.is_alive() and failed == []
    assert steps == ["fence"], "второго события нет"
    assert rig.state() == "fenced" and rig.rules().count("T28") == 1 and len(rig.told(FENCED)) == 1
    assert rig.side.wait_s() is None
