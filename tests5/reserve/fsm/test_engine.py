"""Движок автоматов резерва: переход одной фиксацией, «не мой переход», гонка, действия по ключу, сроки и загрузка
хоста, роль журнала, проекции, журнал переходов.

Цена ошибки: переход оборвался посередине — строка новая, а действие не поставлено (или наоборот), и сценарий
переезда пользователей застрял; два потока одним событием делают переход дважды — два слова второй стороне;
исход действия после перезапуска приходит автомату второй раз; срок шага считается по часам хоста, и прыжок часов
срывает переезд; после перезагрузки хоста срок чужой загрузки не наступает никогда.
"""
from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm import codec, store
from awgbot.agent.reserve.fsm.machines import CASCADE_MAX, RETRY_BASE_S, TableError
from awgbot.agent.reserve.fsm.table import Due, Emit, Event, Row, Send

from ._make import Data, OutView, Ping, journal_into, make, rule

STATES = ("home", "going", "away")
EVENTS = ("go", "arrive", "note", "start:check", "pong", "boom")


def _out(rig, table, **kw):
    spec = rig.spec("out", STATES, EVENTS, table, **kw)
    rig.engine.register(spec)
    return spec


def _n(rig, key="out") -> int:
    data = rig.row(key).data
    assert isinstance(data, Data)
    return data.n


# ── переход ──────────────────────────────────────────────────────────────────

def test_a_transition_writes_the_row_with_the_next_rev_and_the_moment_of_entering(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going")])
    rig.clock.shift(seconds=30)
    assert rig.engine.send("out", Event("go")) == "out.T01"
    row = rig.row("out")
    assert (row.state, row.rev, _n(rig)) == ("going", 1, 1)
    assert row.entered == rig.clock.moment(), "момент входа в состояние не поставлен движком"
    assert rig.engine.trace(5) == ((rig.clock.moment(), "out", "home", "go", "going", 1),)


def test_a_transition_within_the_same_spot_keeps_the_moment_of_entering(rig):
    _out(rig, [rule("out.T01", ["home"], "note")])
    before = rig.row("out").entered
    rig.clock.shift(seconds=30)
    rig.engine.send("out", Event("note"))
    assert (rig.row("out").rev, rig.row("out").entered) == (1, before)


def test_an_event_without_a_rule_is_not_mine_and_writes_nothing(rig):
    _out(rig, [rule("out.T01", ["going"], "arrive", "away")])
    commits = rig.kernel.commits
    assert rig.engine.send("out", Event("arrive")) == ""
    assert rig.row("out").rev == 0 and rig.engine.trace(5) == ()
    assert rig.engine.send("out", Event("never_heard")) == ""
    assert rig.kernel.commits == commits, "«не мой переход» что-то записал"


def test_the_first_rule_whose_guard_holds_wins(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", guard=lambda r, e, f: f.get("ready", False)),
               rule("out.T02", ["home"], "go", "away"),
               rule("out.T03", [], "go", "home")])
    assert rig.engine.send("out", Event("go")) == "out.T02"
    assert rig.row("out").state == "away"
    assert rig.engine.send("out", Event("go")) == "out.T03", "строка с пустым местом не подошла любому состоянию"


def test_a_rule_may_name_a_step_of_the_state(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", step="pkg"),
               rule("out.T02", ["going/eph"], "arrive", "away"),
               rule("out.T03", ["going/pkg"], "arrive", "going", step="eph")])
    rig.engine.send("out", Event("go"))
    assert rig.engine.send("out", Event("arrive")) == "out.T03"
    assert (rig.row("out").state, rig.row("out").step) == ("going", "eph")
    assert rig.engine.trace(1)[0][2:5] == ("going/pkg", "arrive", "going/eph")


def test_facts_are_not_gathered_for_an_event_without_rules(rig):
    calls = []
    spec = rig.spec("out", STATES, EVENTS, [rule("out.T01", ["home"], "go", "going")])
    rig.engine.register(replace(spec, facts=lambda cur: calls.append(1) or {}))
    rig.engine.send("out", Event("arrive"))
    assert calls == []
    rig.engine.send("out", Event("go"))
    assert calls == [1]


# ── атомарность и гонка ──────────────────────────────────────────────────────

def test_a_failure_inside_the_transition_leaves_nothing_behind(rig):
    """Сбой в соседе, которому событие ушло той же транзакцией: ни строки, ни действия, ни события, ни журнала."""
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")],
                    emits=[Emit("evt_reserve_dummy", "", {})], sends=[Send("back", Event("boom"))])])
    rig.engine.register(rig.spec("back", ("idle",), ("boom",),
                                 [rule("back.T01", ["idle"], "boom", fail=RuntimeError("DUMMY"))]))
    with pytest.raises(RuntimeError):
        rig.engine.send("out", Event("go"))
    assert (rig.row("out").state, rig.row("out").rev) == ("home", 0)
    assert rig.effects() == [] and rig.events.emitted == [] and rig.engine.trace(5) == () and rig.kicks == []


def test_two_threads_with_one_event_make_one_transition(tmp_path):
    rig = make(tmp_path)
    gate = threading.Barrier(2)
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")])])
    got: list[str] = []

    def push() -> None:
        gate.wait(5)
        got.append(rig.engine.send("out", Event("go")))
    threads = [threading.Thread(target=push) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(got) == ["", "out.T01"], f"переход сделан не один раз: {got}"
    assert rig.row("out").rev == 1 and len(rig.effects()) == 1


def test_sends_reach_the_neighbour_in_the_same_commit(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", sends=[Send("back", Event("ask"))])])
    rig.engine.register(rig.spec("back", ("idle", "asking"), ("ask",), [rule("back.T01", ["idle"], "ask", "asking")]))
    commits = rig.kernel.commits
    rig.engine.send("out", Event("go"))
    assert rig.kernel.commits == commits + 1
    assert (rig.row("out").state, rig.row("back").state) == ("going", "asking")
    assert [t[1] for t in rig.engine.trace(5)] == ["out", "back"]


def test_an_endless_cascade_is_cut(rig):
    _out(rig, [rule("out.T01", [], "note", sends=[Send("back", Event("note"))])])
    rig.engine.register(rig.spec("back", ("idle",), ("note",),
                                 [rule("back.T01", [], "note", sends=[Send("out", Event("note"))])]))
    with pytest.raises(TableError):
        rig.engine.send("out", Event("note"))
    assert rig.row("out").rev == 0 and rig.row("back").rev == 0
    assert CASCADE_MAX >= 8


# ── действия ─────────────────────────────────────────────────────────────────

def test_an_effect_runs_after_the_commit_once_and_its_outcome_is_an_event(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")], episode="0123456789abcdef"),
               rule("out.T02", ["going"], "pong", "away")])
    ran: list[tuple[object, str]] = []
    rig.engine.executor(Ping, lambda effect, key: ran.append((effect, key)) or Event("pong"))
    rig.engine.send("out", Event("go"))
    assert ran == [] and rig.kicks == [1], "действие исполнено в транзакции перехода или такт не разбужен"
    assert rig.effects() == [("out:0123456789abcdef:1:0", "wait")]
    rig.engine.tick()
    assert ran == [(Ping("a"), "out:0123456789abcdef:1:0")]
    assert rig.row("out").state == "away" and rig.effects() == [("out:0123456789abcdef:1:0", "done")]
    rig.engine.tick()
    assert len(ran) == 1, "исполненное действие исполнено второй раз"


def test_an_effect_without_an_outcome_waits_and_is_retried_by_the_monotonic_clock(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")]),
               rule("out.T02", ["going"], "pong", "away")])
    answers: list[Event | None] = [None, None, Event("pong")]
    calls: list[float] = []

    def run(effect: object, key: str) -> Event | None:
        calls.append(rig.mono[0])
        return answers.pop(0)
    rig.engine.executor(Ping, run)
    rig.engine.send("out", Event("go"))
    rig.engine.tick()
    rig.engine.tick()
    assert len(calls) == 1, "повтор без паузы"
    rig.clock.shift(hours=5)                              # часы хоста прыгнули — пауза по монотонным
    rig.engine.tick()
    assert len(calls) == 1
    rig.mono[0] += RETRY_BASE_S
    rig.engine.tick()
    assert len(calls) == 2
    rig.mono[0] += RETRY_BASE_S * 2
    rig.engine.tick()
    assert len(calls) == 3 and rig.row("out").state == "away"


def test_the_owner_reads_its_own_row_and_the_initial_one_before_the_first_move(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going")])
    assert rig.engine.row("out").state == "home" and rig.engine.row("out").rev == 0
    rig.engine.send("out", Event("go"))
    assert rig.engine.row("out").state == "going"
    with pytest.raises(TableError):
        rig.engine.row("back")                                            # автомат не зарегистрирован


def test_an_outcome_from_outside_closes_the_waiting_effect_at_once_and_only_once(rig):
    """Подтверждение второй стороны приходит не ответом исполнителя: действие закрывается сразу (не дожидаясь
    очередного повтора), исход идёт автомату один раз, повторов больше нет; чужой и уже закрытый ключ — ничего."""
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")], episode="0123456789abcdef"),
               rule("out.T02", ["going"], "pong", "away")])
    calls: list[str] = []
    rig.engine.executor(Ping, lambda effect, key: calls.append(key))        # попытка без исхода
    rig.engine.send("out", Event("go"))
    rig.engine.tick()
    key = "out:0123456789abcdef:1:0"
    assert calls == [key] and rig.effects() == [(key, "wait")]
    assert rig.engine.done("out:ffffffffffffffff:1:0", Event("pong")) is False and rig.row("out").state == "going"
    assert rig.engine.done(key, Event("pong")) is True
    assert rig.row("out").state == "away" and rig.effects() == [(key, "done")]
    assert rig.engine.done(key, Event("pong")) is False, "исход закрытого действия принят второй раз"
    rig.mono[0] += RETRY_BASE_S * 4
    rig.engine.tick()
    assert calls == [key], "закрытое действие повторено"


def test_an_outcome_from_outside_in_a_rolled_back_transaction_closes_nothing(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")], episode="0123456789abcdef"),
               rule("out.T02", ["going"], "pong", "away")])
    rig.engine.executor(Ping, lambda effect, key: None)
    rig.engine.send("out", Event("go"))
    key = "out:0123456789abcdef:1:0"
    with pytest.raises(RuntimeError):
        with rig.kernel.tx(immediate=True, owner="reserve") as cur:
            assert rig.engine.done(key, Event("pong"), cur=cur) is True
            raise RuntimeError("откат")
    assert rig.row("out").state == "going" and rig.effects() == [(key, "wait")]


def test_a_failing_executor_is_no_outcome(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")])])

    def run(effect: object, key: str) -> Event | None:
        raise RuntimeError("DUMMY")
    rig.engine.executor(Ping, run)
    rig.engine.send("out", Event("go"))
    rig.engine.tick()
    assert rig.effects()[0][1] == "wait" and rig.row("out").state == "going"


def test_effects_of_one_machine_run_in_the_order_they_were_put(rig):
    _out(rig, [rule("out.T01", ["home"], "note", effects=[Ping("a"), Ping("b")]),
               rule("out.T02", ["home"], "pong", bump=False)])
    ran: list[str] = []
    hold = [True]

    def run(effect: object, key: str) -> Event | None:
        assert isinstance(effect, Ping)
        if effect.what == "a" and hold[0]:
            return None                                   # первое ждёт — второе его не обгоняет
        ran.append(effect.what)
        return Event("pong")
    rig.engine.executor(Ping, run)
    rig.engine.send("out", Event("note"))
    rig.engine.tick()
    assert ran == []
    hold[0] = False
    rig.mono[0] += RETRY_BASE_S
    rig.engine.tick()
    assert ran == ["a", "b"]


def test_a_move_drops_the_waiting_effects_of_earlier_transitions(rig):
    _out(rig, [rule("out.T01", ["home"], "note", effects=[Ping("a")]),
               rule("out.T02", ["home"], "go", "going", effects=[Ping("b")])])
    rig.engine.send("out", Event("note"))
    rig.engine.send("out", Event("note"))
    assert [s for _k, s in rig.effects()] == ["wait", "wait"], "переход на месте снял действия"
    rig.engine.send("out", Event("go"))
    assert [s for _k, s in rig.effects()] == ["gone", "gone", "wait"]


def test_after_a_restart_an_effect_caught_running_waits_again_and_its_outcome_comes_once(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")]),
               rule("out.T02", ["going"], "pong", "away")])
    rig.engine.send("out", Event("go"))
    with rig.kernel.tx(immediate=True) as cur:
        assert store.effect_run(cur, rig.effects()[0][0])   # процесс умер посреди исполнения
    again = rig.restart()
    _out(again, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")]),
                 rule("out.T02", ["going"], "pong", "away")])
    ran: list[str] = []
    again.engine.executor(Ping, lambda effect, key: ran.append(key) or Event("pong"))
    again.engine.start()
    assert again.effects()[0][1] == "wait"
    again.engine.tick()
    again.engine.tick()
    assert len(ran) == 1 and again.row("out").state == "away" and again.row("out").rev == 2


def test_an_effect_with_an_op_is_run_by_the_executor_of_the_op(rig):
    from awgbot.agent.reserve.fsm.table import Call
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Call(Ping("dns"))]),
               rule("out.T02", ["going"], "pong", "away")])
    seen: list[object] = []
    rig.engine.executor(Ping, lambda effect, key: seen.append(effect) or Event("pong"))
    rig.engine.send("out", Event("go"))
    rig.engine.tick()
    assert seen == [Call(Ping("dns"))] and rig.row("out").state == "away"


def test_an_effect_without_an_executor_stays_in_the_queue(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")])])
    rig.engine.send("out", Event("go"))
    rig.engine.tick()
    assert rig.effects()[0][1] == "wait"


# ── старт ────────────────────────────────────────────────────────────────────

def test_the_start_creates_the_rows_and_sends_agent_started_then_the_start_events(rig):
    _out(rig, [rule("out.T01", [], "agent_started", bump=False, emits=[Emit("evt_reserve_dummy", "started", {})]),
               rule("out.T02", ["home"], "start:check", "going")])
    rig.engine.start()
    assert rig.row("out").state == "going"
    assert [(t[3]) for t in rig.engine.trace(5)] == ["agent_started", "start:check"]
    assert rig.kernel.conn().execute("SELECT COUNT(*) FROM rsv_machine").fetchone()[0] == 1


# ── сроки ────────────────────────────────────────────────────────────────────

def _timed(rig):
    return [rule("out.T01", ["home"], "go", "going", due=lambda f: rig.engine.due(60)),
            rule("out.T02", ["going"], "due", "away", due=lambda f: None),
            rule("out.T03", ["going"], "host_rebooted", "home", due=lambda f: None)]


def test_a_due_of_the_same_boot_comes_by_the_monotonic_clock_and_a_host_clock_jump_does_not_move_it(rig):
    _out(rig, _timed(rig))
    rig.engine.send("out", Event("go"))
    due = rig.row("out").due
    assert due is not None and (due.mono, due.boot) == (1060.0, "boot-1")
    rig.clock.shift(hours=3)                              # часы хоста прыгнули вперёд
    rig.engine.tick()
    assert rig.row("out").state == "going", "срок наступил по часам хоста"
    rig.mono[0] += 59
    rig.engine.tick()
    assert rig.row("out").state == "going"
    rig.mono[0] += 1
    rig.engine.tick()
    assert rig.row("out").state == "away" and rig.row("out").due is None



def test_a_new_due_wakes_the_tick_at_its_moment(rig):
    """Срок исполняется побудкой такта, а не ожиданием очередного: переход, поставивший срок, после фиксации
    называет время до него, такт до срока — остаток. Цена ошибки: срок строки автомата опаздывает на такт модуля."""
    _out(rig, _timed(rig))
    rig.engine.send("out", Event("go"))
    assert rig.wakes == [60.0]
    rig.mono[0] += 20
    rig.engine.tick()
    assert rig.wakes == [60.0, 40.0]
    rig.mono[0] += 40
    rig.engine.tick()
    assert rig.row("out").state == "away" and rig.wakes == [60.0, 40.0], "срока больше нет — будить не к чему"


def test_a_due_that_came_without_a_transition_does_not_spin_the_tick(rig):
    """Наступивший срок, на который у таблицы нет перехода, ждёт очередного такта: побудки «через ноль» нет."""
    _out(rig, [rule("out.T01", ["home"], "go", "going", due=lambda f: rig.engine.due(60))])
    rig.engine.send("out", Event("go"))
    rig.mono[0] += 61
    rig.wakes.clear()
    rig.engine.tick()
    assert rig.row("out").state == "going" and rig.wakes == []


def test_a_due_rebased_from_another_boot_wakes_for_what_is_left(rig):
    """Срок чужой загрузки хоста судит такт; оставшийся после него срок переставлен на нынешнюю загрузку — и такт
    будится на его остаток."""
    _out(rig, [rule("out.T01", ["home"], "go", "going", due=lambda f: rig.engine.due(60))])
    rig.engine.send("out", Event("go"))
    rig.boot[0] = "boot-2"
    again = rig.restart()
    _out(again, [rule("out.T01", ["home"], "go", "going", due=lambda f: again.engine.due(60))])
    again.wakes.clear()
    again.engine.tick()
    due = again.row("out").due
    assert due is not None and due.boot == "boot-2"
    assert again.wakes == [pytest.approx(60, abs=1)]


def test_a_due_of_another_boot_is_one_host_rebooted_at_the_start(rig):
    _out(rig, _timed(rig))
    rig.engine.send("out", Event("go"))
    was = rig.row("out").due
    again = rig.restart()
    again.boot[0], again.mono[0] = "boot-2", 5.0          # перезагрузка хоста: монотонные часы с нуля
    _out(again, _timed(again))
    again.engine.start()
    assert again.row("out").state == "home", "автомат не узнал о перезагрузке хоста"
    events = [t[3] for t in again.engine.trace(9)]
    assert events.count("host_rebooted") == 1 and was is not None
    again.engine.tick()
    assert [t[3] for t in again.engine.trace(9)].count("host_rebooted") == 1


def test_a_due_left_with_a_foreign_boot_is_rebased_by_its_moment(rig):
    """Таблица о перезагрузке не сказала ничего — срок переносится на нынешнюю загрузку по своему моменту."""
    def table(r):
        return [rule("out.T01", ["home"], "go", "going", due=lambda f: r.engine.due(60)),
                rule("out.T02", ["going"], "due", "away", due=lambda f: None)]
    _out(rig, table(rig))
    rig.engine.send("out", Event("go"))
    rig.clock.shift(seconds=20)                           # до срока по моменту — 40 с
    again = rig.restart()
    again.boot[0], again.mono[0] = "boot-2", 5.0
    _out(again, table(again))
    again.engine.start()
    due = again.row("out").due
    assert due is not None and (due.boot, due.mono) == ("boot-2", 45.0) and again.row("out").state == "going"
    again.mono[0] = 44.0
    again.engine.tick()
    assert again.row("out").state == "going"
    again.mono[0] = 45.0
    again.engine.tick()
    assert again.row("out").state == "away"


def test_with_the_boot_unread_the_dues_are_not_judged(rig):
    _out(rig, _timed(rig))
    rig.engine.send("out", Event("go"))
    again = rig.restart()
    _out(again, _timed(again))
    again.engine._boot_read = lambda: (_ for _ in ()).throw(RuntimeError("DUMMY"))   # служба хоста не ответила
    again.mono[0] += 600
    again.engine.tick()
    assert again.row("out").state == "going"


# ── роль журнала, проекции, удаление пары ────────────────────────────────────

def test_the_journal_role_is_written_in_the_commit_of_the_transition(rig):
    rig.engine.journal(journal_into(rig))
    _out(rig, [rule("out.T01", ["home"], "go", "going", role="following")])
    commits = rig.kernel.commits
    rig.engine.send("out", Event("go"))
    assert rig.roles == [("following", "")] and rig.kernel.commits == commits + 1


def test_a_role_without_its_writer_is_an_assembly_error_and_nothing_is_written(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "going", role="holder")])
    with pytest.raises(TableError):
        rig.engine.send("out", Event("go"))
    assert rig.row("out").rev == 0


def test_a_view_is_the_projection_of_the_owner_and_opens_no_write(rig):
    def view(row: Row) -> OutView:
        assert isinstance(row.data, Data)
        return OutView(state=row.state, n=row.data.n)
    rig.engine.register(rig.spec("out", STATES, EVENTS, [rule("out.T01", ["home"], "go", "going")]), view=view)
    commits = rig.kernel.commits
    assert rig.engine.view(OutView) == OutView("home", 0)
    rig.engine.send("out", Event("go"))
    assert rig.engine.view(OutView) == OutView("going", 1)
    assert rig.kernel.commits == commits + 1
    with pytest.raises(TableError):
        rig.engine.view(Data)


def test_clear_pair_sends_unpair_to_every_machine_in_the_callers_commit(rig):
    _out(rig, [rule("out.T01", [], "unpair", "home")], first="away")
    rig.engine.register(rig.spec("back", ("idle", "asking"), ("ask",), [rule("back.T01", [], "unpair", "idle")],
                                 first="asking"))
    commits = rig.kernel.commits
    with rig.kernel.tx(immediate=True) as cur:
        rig.engine.clear_pair(cur)
    assert (rig.row("out").state, rig.row("back").state) == ("home", "idle") and rig.kernel.commits == commits + 1


# ── журнал переходов и сборка ────────────────────────────────────────────────

def test_the_trace_keeps_the_last_rows_only(rig, monkeypatch):
    monkeypatch.setattr(store, "TRACE_KEEP", 5)
    _out(rig, [rule("out.T01", ["home"], "note")])
    for _ in range(12):
        rig.engine.send("out", Event("note"))
    assert rig.kernel.conn().execute("SELECT COUNT(*) FROM rsv_trace").fetchone()[0] == 5
    assert [t[5] for t in rig.engine.trace(3)] == [10, 11, 12]


@pytest.mark.parametrize("table", [
    [rule("out.T01", ["home"], "go"), rule("out.T01", ["home"], "arrive")],        # номер строки повторяется
    [rule("out.T01", ["nowhere"], "go")],                                           # состояние вне перечня
    [rule("out.T01", ["home"], "unheard")],                                         # событие вне перечня
])
def test_a_table_out_of_shape_is_refused_at_the_assembly(rig, table):
    with pytest.raises(TableError):
        _out(rig, table)


def test_a_rule_leading_out_of_the_states_is_refused_and_nothing_is_written(rig):
    _out(rig, [rule("out.T01", ["home"], "go", "nowhere")])
    with pytest.raises(TableError):
        rig.engine.send("out", Event("go"))
    assert rig.row("out").state == "home"


# ── тела в базе ──────────────────────────────────────────────────────────────

def test_the_codec_gives_back_what_was_written():
    value = Data(n=3, notes=("a", "b"))
    wrapped = {"k": (1, 2.5, None, True, value), "due": Due(at="2026-01-15T12:00:00+00:00", mono=1.5, boot="b")}   # type: ignore[arg-type]
    assert codec.load(codec.dump(wrapped)) == wrapped


@pytest.mark.parametrize("text", [
    '{"$c":"tests5.reserve.fsm._make:Data","f":{"n":1,"extra":2}}',                 # незнакомое поле
    '{"$c":"os.path:join","f":{}}',                                                 # класс вне продукта
    '{"$c":"tests5.reserve.fsm._make:make","f":{}}',                                # не датакласс
    '{"$x":1}', "[1]", "not json",
])
def test_the_codec_refuses_what_it_did_not_write(text):
    with pytest.raises(codec.CodecError):
        codec.load(text)


def test_the_codec_refuses_to_write_a_foreign_object():
    with pytest.raises(codec.CodecError):
        codec.dump({"k": object()})


# ── исполнение в пуле ────────────────────────────────────────────────────────

def test_with_a_pool_the_effect_runs_off_the_tick_and_wakes_the_tick_for_the_next(tmp_path):
    from concurrent import futures
    pool = futures.ThreadPoolExecutor(max_workers=2)
    try:
        rig = make(tmp_path, pool=pool)
        _out(rig, [rule("out.T01", ["home"], "go", "going", effects=[Ping("a")]),
                   rule("out.T02", ["going"], "pong", "away")])
        done = threading.Event()
        gate = threading.Event()

        def run(effect: object, key: str) -> Event | None:
            gate.wait(5)
            done.set()
            return Event("pong")
        rig.engine.executor(Ping, run)
        rig.engine.send("out", Event("go"))
        rig.engine.tick()
        assert rig.row("out").state == "going", "такт ждал исполнителя"
        gate.set()
        assert done.wait(5)
    finally:
        pool.shutdown(wait=True)
    assert rig.row("out").state == "away" and len(rig.kicks) >= 2
