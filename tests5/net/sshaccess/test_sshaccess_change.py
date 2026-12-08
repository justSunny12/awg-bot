"""Приём смены порта входа: проверки до смены, запись намерения раньше таблицы и задания, ответ состоянием сразу.

Цена ошибки: sshd переведён на порт, который таблица ещё не открыла, — администратор теряет SSH; вызов висит до
семи минут и через две говорит «не ответил», хотя смена идёт; второе нажатие ставит второе задание; перезапуск
агента между запуском задания и записью теряет исход навсегда; порт меняется в конфиге, которым владеет OMV, и OMV
возвращает его при следующем применении; отказ до смены всё же что-то записал.
"""
from __future__ import annotations

import pytest

from awgbot.agent.sshaccess import model
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock, refused

from ._make import Scene, sshaccess_stand

TICK = "sshaccess.change"


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def test_the_call_answers_the_state_with_the_change_while_the_job_runs(tmp_path):
    scene = Scene(table=22, listening=(22,))
    st, _ = sshaccess_stand(tmp_path, scene)
    scene.peek = lambda: st.api.port().change
    got = st.api.port_change(2222)
    assert got.change is not None and (got.change.before, got.change.after) == (22, 2222)
    assert (got.table, got.drift) == (2222, False), "идущая смена названа расхождением"
    assert scene.writes() == [("firewall.ssh_port_put", 2222), ("host.sshd_port_put", 2222)], \
        "sshd переведён раньше, чем таблица открыла новый порт"
    assert scene.peeked and scene.peeked[0] is not None, "запись намерения — после постановки таблицы"
    assert "job.wait" not in scene.ops(), "вызов ждал исхода задания"
    assert TICK in st.sched.woken(), "такт смены не разбужен"
    assert st.events.kinds() == []


def test_a_second_call_while_the_change_runs_is_busy_and_starts_nothing(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(22,)))
    st.api.port_change(2222)
    with pytest.raises(ApiError) as e:
        st.api.port_change(2223)
    assert (e.value.name, e.value.data) == ("busy", {"why": "job", "kind": "sshdport"})
    assert scene.ops("host.sshd_port_put") == ["host.sshd_port_put"], "второе задание запущено"


def test_sshd_already_on_the_port_moves_only_the_table_and_starts_no_job(tmp_path):
    """Таблица 2222, sshd на 22: смена на 22 кончается в вызове — таблица за sshd, задания, записи и события нет."""
    st, scene = sshaccess_stand(tmp_path, Scene(table=2222, listening=(22,)))
    got = st.api.port_change(22)
    assert scene.settled() == [(22, True)] and "host.sshd_port_put" not in scene.ops()
    assert (got.table, got.drift, got.change) == (22, False, None)
    assert st.events.kinds() == [] and TICK not in st.sched.woken()


def test_unknown_ports_of_sshd_change_nothing(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=None))
    e = refused(st.api.port_change, 2222)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "host.sshd_listening")
    assert scene.writes() == [] and st.api.port().change is None


def test_the_same_port_is_refused_before_the_busy_check_and_writes_nothing(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(22,)))
    with pytest.raises(ApiError) as e:
        st.api.port_change(22)
    assert _why(e) == ("failed", "same") and e.value.data.get("port") == 22
    assert "host.port_busy" not in scene.ops(), "свой порт сочтён занятым раньше, чем «тот же»"
    assert scene.writes() == []


def test_a_taken_port_is_refused_with_its_process_and_writes_nothing(tmp_path):
    scene = Scene()
    scene.busy = {8080: "nginx"}
    st, _ = sshaccess_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.port_change(8080)
    assert _why(e) == ("failed", "port_taken") and (e.value.data.get("port"), e.value.data.get("by")) == (8080, "nginx")
    assert scene.writes() == [] and st.api.port().change is None


def test_busy_is_not_a_reason_of_a_failure_any_more():
    words = {v for k, v in vars(model).items() if k.isupper() and isinstance(v, str)}
    assert model.PORT_TAKEN == "port_taken" and "busy" not in words


def test_an_unknown_busy_answer_changes_nothing(tmp_path):
    scene = Scene()
    scene.busy_unknown = True
    st, _ = sshaccess_stand(tmp_path, scene)
    e = refused(st.api.port_change, 2222)
    assert (e.name, e.data.get("via")) == ("unavailable", "core"), "«не узнать, занят ли» стало «свободен»"
    assert scene.writes() == []


@pytest.mark.parametrize("kind", ["omv", "generator"])
def test_a_foreign_owner_is_refused_with_its_kind_and_the_first_listening_port(tmp_path, kind):
    st, scene = sshaccess_stand(tmp_path, Scene(owner=kind, listening=(2200, 2201)))
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert _why(e) == ("failed", "foreign_owner")
    assert (e.value.data.get("kind"), e.value.data.get("listening")) == (kind, 2200)
    assert scene.writes() == []


def test_a_foreign_owner_with_unknown_ports_names_no_listening_port(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(owner="omv", listening=None))
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert _why(e) == ("failed", "foreign_owner")
    assert e.value.data.get("listening") is None, "незнание порта показано догадкой"
    assert scene.writes() == []


def test_an_unknown_owner_changes_nothing(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(owner=None))
    e = refused(st.api.port_change, 2222)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "host.sshd_owner")
    assert scene.writes() == [], "владельца не узнали, а порт всё же меняли"


def test_a_table_that_did_not_stand_drops_the_change_and_starts_no_job(tmp_path):
    scene = Scene(table=22, listening=(22,))
    scene.put_refused = {2222}
    st, _ = sshaccess_stand(tmp_path, scene)
    e = refused(st.api.port_change, 2222)
    assert e.name == "unavailable" and "host.sshd_port_put" not in scene.ops()
    assert st.api.port().change is None and scene.table == 22
    st.sched.run_woken()
    assert st.events.kinds() == [], "отказ входа сказан событием"


def test_a_job_that_did_not_start_returns_the_table_and_drops_the_change(tmp_path):
    scene = Scene(table=22, listening=(22,))
    scene.start_refusal = "failed"
    st, _ = sshaccess_stand(tmp_path, scene)
    e = refused(st.api.port_change, 2222)
    assert e.name == "unavailable"
    assert scene.settled() == [(2222, False), (22, True)] and scene.table == 22
    assert st.api.port().change is None
    st.sched.run_woken()
    assert st.events.kinds() == []


def test_a_lost_answer_to_the_start_keeps_the_change_and_the_table(tmp_path):
    """Ответ на запуск не пришёл — задание могло начаться: таблица остаётся на новом порту, смену доведёт такт."""
    scene = Scene(table=22, listening=(22,))
    scene.start_refusal = "timeout"
    st, _ = sshaccess_stand(tmp_path, scene)
    e = refused(st.api.port_change, 2222)
    assert (e.name, e.data.get("via"), e.data.get("code")) == ("unavailable", "core", "timeout")
    assert scene.table == 2222 and st.api.port().change is not None
    assert TICK in st.sched.woken()
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert e.value.name == "busy", "повтор принят вторым разом"


def test_an_unknown_reread_after_the_accept_is_a_state_not_a_refusal(tmp_path):
    scene = Scene(table=22, listening=(22,))
    st, _ = sshaccess_stand(tmp_path, scene)
    reads = [0]
    real = scene._listening

    def second_refuses():
        reads[0] += 1
        if reads[0] > 1:
            raise scene.refusal("host.sshd_listening", "timeout")
        return real()
    scene.host.reset("host.sshd_listening").answer_with("host.sshd_listening", second_refuses)
    got = st.api.port_change(2222)
    assert got.sshd == "unknown" and got.change is not None and got.table == 2222


def test_the_tick_does_not_judge_in_the_middle_of_a_slow_table_placement(tmp_path):
    """Приём медлит на постановке таблицы дольше срока молодой записи, такт приходит посреди: он не судит (замок
    приёма), иначе вернул бы таблицу до того, как приём её поставит, — таблица на новом, sshd на прежнем, записи нет."""
    clock = FakeClock()
    scene = Scene(table=22, listening=(22,))
    st, _ = sshaccess_stand(tmp_path, scene, clock=clock)
    once = [True]

    def judge_meanwhile():
        if once[0]:
            once[0] = False
            clock.shift(seconds=200)
            st.tick(TICK)
    scene.peek = judge_meanwhile
    got = st.api.port_change(2222)
    assert st.events.kinds() == [], "такт рассудил смену посреди приёма"
    assert scene.ops("host.sshd_port_put") == ["host.sshd_port_put"] and got.change is not None
    st.tick(TICK)
    assert st.events.kinds() == [("evt_firewall_ssh_port_change", "done")] and scene.table == 2222
