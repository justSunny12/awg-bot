"""Доведение смены порта тактом `sshaccess.change`: ровно одно событие исхода, таблица по исходу, потерянный итог
судит факт — а не узнать и факт — не трогается ничего.

Цена ошибки: sshd перешёл, а таблицу вернули по незнанию — администратор заперт снаружи; исход звучит дважды или ни
разу; перезапуск агента посреди смены теряет исход; штатная смена звучит тревогой «вход закрыт».
"""
from __future__ import annotations

import pytest

from awgbot.agent.sshaccess.change import REVIVE_TRIES
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import OnStart
from awgbot.agent.sshaccess.change import HOW
from tests5.kit import FakeClock

from ._make import Scene, sshaccess_stand

TICK, EVT = "sshaccess.change", "evt_firewall_ssh_port_change"


def _accepted(tmp_path, scene: Scene | None = None, **kw):
    st, scene = sshaccess_stand(tmp_path, scene or Scene(table=22, listening=(22,)), **kw)
    st.api.port_change(2222)
    return st, scene


def _tick(st) -> None:
    try:
        st.tick(TICK)
    except HostRefused:
        pass                                     # ход повторит планировщик


def test_the_change_tick_runs_on_start(tmp_path):
    st, _ = sshaccess_stand(tmp_path)
    job = {j.name: j for j in st.built.jobs}[TICK]
    assert isinstance(job.when, OnStart), "запись, пережившая перезапуск агента, не доводится"


def test_a_job_that_ended_ok_says_done_once_and_drops_the_change(tmp_path):
    st, scene = _accepted(tmp_path)
    st.tick(TICK)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")], "исход сказан не один раз"
    assert dict(st.events.of(EVT)[0].fields) == {"before": 22, "after": 2222}
    assert st.api.port().change is None and scene.table == 2222


@pytest.mark.parametrize(("why", "how"), sorted(HOW.items()))
def test_every_refusal_of_the_job_returns_the_table_and_says_failed_with_its_reason(tmp_path, why, how):
    scene = Scene(table=22, listening=(22,))
    scene.job_end = ("refused", why)
    st, _ = _accepted(tmp_path, scene)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")]
    f = dict(st.events.of(EVT)[0].fields)
    assert (f["before"], f["after"], f["reason"]) == (22, 2222, how)
    assert "/etc/ssh/sshd_config" in str(f.get("os")), "файл остановки не назван"
    assert scene.settled()[-1] == (22, True) and scene.table == 22, "таблица не возвращена"
    assert st.api.port().change is None


def test_a_job_out_of_time_is_slow(tmp_path):
    scene = Scene(table=22, listening=(22,))
    scene.job_end = ("timeout", None)
    st, _ = _accepted(tmp_path, scene)
    st.tick(TICK)
    assert st.events.of(EVT)[0].fields["reason"] == "slow" and scene.table == 22


def test_a_return_that_did_not_stand_keeps_the_table_setting_on_the_old_port(tmp_path):
    scene = Scene(table=22, listening=(22,))
    scene.job_end = ("refused", "sshd_check")
    st, _ = _accepted(tmp_path, scene)
    scene.put_refused = {22}
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")] and scene.table == 22


def test_the_drift_tick_is_silent_while_the_change_runs(tmp_path):
    st, scene = _accepted(tmp_path)               # таблица 2222, sshd ещё на 22
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [], "штатная смена названа расхождением"
    assert st.api.port().drift is False
    st.tick(TICK)
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [(EVT, "done")]


def test_the_drift_tick_keeps_its_mark_while_the_change_runs(tmp_path):
    """Сказано о 2222; смена на 2223 идёт и срывается — расхождение 2222 то же, второго слова нет: такт смены
    отметку не снял."""
    scene = Scene(table=22, listening=(2222,), owner="")
    scene.job_end = ("refused", "sshd_check")
    st, _ = sshaccess_stand(tmp_path, scene)
    st.tick("sshaccess.drift")
    st.api.port_change(2223)
    st.tick("sshaccess.drift")
    st.tick(TICK)
    st.tick("sshaccess.drift")
    assert [k for k, _ in st.events.kinds()].count("evt_firewall_ssh_port_locked") == 1, \
        "идущая смена сняла отметку «уже сказано»"


@pytest.mark.parametrize(("listening", "variant", "table"), [((2222,), "done", 2222), ((22,), "failed", 22),
                                                             ], ids=["new", "old"])
def test_a_lost_result_is_judged_by_where_sshd_listens(tmp_path, listening, variant, table):
    st, scene = _accepted(tmp_path)
    scene.wait_unknown = True
    scene.listening = listening
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, variant)] and scene.table == table
    if variant == "failed":
        assert st.events.of(EVT)[0].fields["reason"] == "interrupted"


@pytest.mark.parametrize("conf", [(2222,), (22,)], ids=["conf-new", "conf-old"])
def test_sshd_left_listening_on_nothing_is_raised_on_the_old_port_before_the_outcome(tmp_path, conf):
    """Задание убито между остановкой и запуском sshd: новых входов нет вовсе. Сказать «не изменён» и уйти — оставить
    сервер без входа."""
    st, scene = _accepted(tmp_path)
    scene.wait_unknown, scene.listening, scene.effective = True, (), conf
    st.tick(TICK)
    assert scene.writes()[-2:] == [("firewall.ssh_port_put", 22), ("host.sshd_port_put", 22)]
    assert st.events.kinds() == [] and st.api.port().change is not None, "исход сказан, пока входа нет"
    scene.running = True
    st.tick(TICK)
    assert scene.ops("host.sshd_port_put") == ["host.sshd_port_put"] * 2, "второе задание поверх идущего"
    scene.running, scene.listening, scene.effective = False, (22,), (22,)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")] and st.events.of(EVT)[0].fields["reason"] == "interrupted"
    assert scene.table == 22 and scene.ops("host.sshd_port_put") == ["host.sshd_port_put"] * 2


def test_a_dead_sshd_is_raised_a_few_times_and_then_the_outcome_is_said(tmp_path):
    st, scene = _accepted(tmp_path)
    scene.wait_unknown, scene.listening, scene.effective = True, (), (22,)
    for n in range(REVIVE_TRIES):
        st.tick(TICK)
        assert st.events.kinds() == [] and len(scene.ops("host.sshd_port_put")) == 2 + n
    scene.effective = (2222,)                    # и конфиг на новом порту: ещё одного задания после исхода быть не должно
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")] and len(scene.ops("host.sshd_port_put")) == 1 + REVIVE_TRIES
    assert st.events.of(EVT)[0].fields["reason"] == "down", "входа нет, а сказано «порт прежний»"
    scene.wait_unknown, scene.listening = False, (22,)
    st.api.port_change(2223)
    scene.wait_unknown, scene.listening = True, ()
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")], "счёт попыток перешёл на следующую смену"


@pytest.mark.parametrize("code, said", [("busy", []), ("failed", [(EVT, "failed")])], ids=["later", "refused"])
def test_a_raise_that_was_not_accepted_waits_or_ends(tmp_path, code, said):
    st, scene = _accepted(tmp_path)
    scene.wait_unknown, scene.listening, scene.effective, scene.start_refusal = True, (), (22,), code
    _tick(st)
    assert st.events.kinds() == said and (st.api.port().change is None) is bool(said)


def _interrupted(tmp_path, conf: tuple[int, ...] | None):
    st, scene = _accepted(tmp_path)
    scene.wait_unknown, scene.effective = True, conf
    return st, scene


def test_an_interrupted_change_returns_the_config_left_on_the_new_port(tmp_path):
    """Задание убито до перезапуска sshd: конфиг на новом порту, таблица на прежнем — первый же перезапуск sshd
    запер бы администратора."""
    st, scene = _interrupted(tmp_path, (2222,))
    st.tick(TICK)
    assert scene.writes()[-2:] == [("firewall.ssh_port_put", 22), ("host.sshd_port_put", 22)]
    assert st.events.kinds() == [(EVT, "failed")] and st.api.port().change is None


@pytest.mark.parametrize("conf", [(22,), (22, 2222), ()], ids=["old", "both", "none"])
def test_an_interrupted_change_with_the_old_port_in_the_config_starts_nothing(tmp_path, conf):
    st, scene = _interrupted(tmp_path, conf)
    st.tick(TICK)
    assert scene.ops("host.sshd_port_put") == ["host.sshd_port_put"] and st.events.kinds() == [(EVT, "failed")]


def test_a_return_of_the_config_refused_for_a_while_is_repeated(tmp_path):
    st, scene = _interrupted(tmp_path, (2222,))
    scene.start_refusal = "busy"
    _tick(st)
    assert st.events.kinds() == [] and st.api.port().change is not None, "временный отказ оставил конфиг на новом порту"
    scene.start_refusal = None
    _tick(st)
    assert scene.writes()[-1] == ("host.sshd_port_put", 22) and st.events.kinds() == [(EVT, "failed")]


@pytest.mark.parametrize("what", ["read", "start"])
def test_a_config_that_cannot_be_returned_does_not_hold_the_outcome(tmp_path, what):
    st, scene = _interrupted(tmp_path, (2222,))
    if what == "read":
        scene.effective_refused = True
    else:
        scene.start_refusal = "failed"
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")] and scene.table == 22


def test_a_lost_result_with_unknown_ports_touches_nothing(tmp_path):
    """Не узнать — не «не удалось»: таблица остаётся на новом порту, запись стоит, события нет."""
    st, scene = _accepted(tmp_path)
    scene.wait_unknown = True
    scene.listening = None
    _tick(st)
    assert st.events.kinds() == [] and scene.table == 2222, "таблица возвращена по незнанию"
    assert scene.settled() == [(2222, False)]
    scene.listening = (2222,)
    _tick(st)
    assert st.events.kinds() == [(EVT, "done")]


def test_a_lost_result_while_a_job_of_the_kind_runs_waits(tmp_path):
    st, scene = _accepted(tmp_path)
    scene.wait_unknown, scene.running = True, True
    assert st.tick(TICK) is not None, "следующий взгляд не назначен"
    assert st.events.kinds() == [] and st.api.port().change is not None


def test_a_change_without_a_job_number_after_a_restart_is_judged_by_the_fact(tmp_path):
    clock = FakeClock()
    scene = Scene(table=22, listening=(22,))
    scene.start_refusal = "timeout"
    st, _ = sshaccess_stand(tmp_path, scene, clock=clock)
    with pytest.raises(Exception):
        st.api.port_change(2222)
    assert st.tick(TICK) is not None and st.events.kinds() == [], "молодая запись без номера рассужена"
    clock.shift(seconds=200)
    scene.listening = (2222,)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")]


def test_after_the_change_the_port_is_settled_without_drift(tmp_path):
    st, _ = _accepted(tmp_path)
    st.tick(TICK)
    got = st.api.port()
    assert (got.table, got.sshd, got.listening, got.drift, got.change) == (2222, "listening", [2222], False, None)


@pytest.mark.parametrize(("listening", "table", "variant"), [((22,), 22, "failed"), ((2222,), 2222, "done"),
                                                              ((), 22, "failed")], ids=["old", "new", "stopped"])
def test_a_refused_job_puts_the_table_where_sshd_listens(tmp_path, listening, table, variant):
    """Отказ задания — не «sshd на прежнем»: откатный перезапуск мог не встать. Таблица — туда, где sshd по факту;
    sshd на новом — порт сменён, исход `done`."""
    scene = Scene(table=22, listening=(22,))
    scene.job_end = ("refused", "sshd_restart")
    st, _ = _accepted(tmp_path, scene)
    scene.listening = listening
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, variant)]
    if variant == "failed":
        assert st.events.of(EVT)[0].fields["reason"] == "restart"
    assert scene.table == table and scene.settled()[-1] == (table, True)


def test_a_refused_job_with_unknown_ports_touches_nothing(tmp_path):
    scene = Scene(table=22, listening=(22,))
    scene.job_end = ("refused", "sshd_restart")
    st, _ = _accepted(tmp_path, scene)
    scene.listening = None
    _tick(st)
    assert st.events.kinds() == [] and scene.table == 2222 and st.api.port().change is not None
    assert scene.settled() == [(2222, False)], "таблица тронута без чтения портов"


def test_a_malformed_record_is_dropped_once_with_a_journal_line(tmp_path, caplog):
    from awgbot.agent.sshaccess.store import Store
    st, scene = sshaccess_stand(tmp_path)
    store = Store(st.kernel)
    with store.tx():
        store.change_put("{not json")
    with caplog.at_level("WARNING", logger="awgbot.agent.sshaccess"):
        st.tick(TICK)
        st.tick(TICK)
    assert store.change() == "" and st.events.kinds() == []
    assert sum("не по форме" in r.getMessage() for r in caplog.records) == 1
