"""Смена порта SSH на шлюзе — долгая: вызов принимает её и отвечает состоянием, исход доводит такт
`gw.sshaccess.change` ровно одним событием; ожидание задания не держит замок модуля, приём и суд не перемежаются.

Цена ошибки: sshd перешёл, а таблицу обвязки вернули по незнанию — администратор заперт на шлюзе; шаг монитора стоит
до 460 с за ожиданием задания; исход звучит дважды, ни разу или после перезапуска агента теряется; своя смена порта
следом звучит как «порт sshd сменил кто-то другой».
"""
from __future__ import annotations

import threading
from typing import Any, Callable

import pytest

from awgbot.agent.gw.sshaccess.change import REVIVE_TRIES
from awgbot.agent.gw.sshaccess.change import HOW
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.gw.host.model import Reasserted
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock

from ._make import LAN_ADDR, Scene, check, gw_ssh_stand, restart, ssh, table

TICK, EVT, FOLLOWED = "gw.sshaccess.change", "evt_gateway_ssh_port_change", "evt_gateway_ssh_port_followed"


def _scene() -> Scene:
    return Scene(file={"ssh_port": 22}, listening=(22,))


def _accepted(tmp_path, scene: Scene | None = None, **kw: Any):
    st, scene, _ = gw_ssh_stand(tmp_path, scene or _scene(), **kw)
    got = ssh(st).port_change(2222)
    return st, scene, got


def _tick(st) -> Any:
    try:
        return st.tick(TICK)
    except HostRefused:
        return None                              # ход повторит планировщик


def _aside(fn: Callable[[], Any]) -> tuple[bool, list[Any]]:
    """Исполнить `fn` своим потоком (как такт или шаг монитора рядом с действием); ответ — кончил ли он, пока
    вызывающий держит то, что держит, и что `fn` вернул."""
    out: list[Any] = []
    t = threading.Thread(target=lambda: out.append(fn()), daemon=True)
    t.start()
    t.join(timeout=10)
    return not t.is_alive(), out


def _hook(scene: Scene, op: str, before: Callable[[], None]) -> None:
    """Перед ответом службы хоста на `op` (один раз) сделать `before`."""
    scene.host.reset(op)
    once = [True]
    answers = {"fw.gw_local_put": scene._local_put, "job.wait": scene._wait}

    def run(**args: Any) -> Any:
        if once[0]:
            once[0] = False
            before()
        return answers[op](**args)
    scene.host.answer_with(op, scene._logged(op, run))


# ── 1. приём ─────────────────────────────────────────────────────────────────

def test_the_call_answers_with_the_running_change_and_waits_for_nothing(tmp_path):
    st, scene, got = _accepted(tmp_path)
    assert got.change is not None and (got.change.before, got.change.after) == (22, 2222)
    assert (got.table, got.drift) == (2222, False), "идущая смена названа расхождением"
    assert scene.port_writes() == [("file", 2222), ("reassert", "ssh_port"), ("sshd", 2222)]
    assert "job.wait" not in scene.ops(), "вызов ждал исхода задания"
    assert TICK in st.sched.woken(), "такт смены не разбужен"
    assert st.events.kinds() == []


def test_the_wait_for_the_job_does_not_hold_the_module_lock(tmp_path):
    """Такт ждёт задание до 460 с — шаг монитора `follow` в это время не стоит."""
    st, scene, _ = _accepted(tmp_path)
    seen: list[tuple[bool, list[Any]]] = []
    _hook(scene, "job.wait", lambda: seen.append(_aside(lambda: st.api.follow(scene.probe(table(ports=(2222,)))))))
    st.tick(TICK)
    assert seen and seen[0][0], "шаг монитора ждал, пока такт ждёт задание"
    followed, checks = seen[0][1][0]
    assert followed is None and check(checks, "ssh_port").heal is True
    assert st.events.kinds() == [(EVT, "done")]


def test_the_tick_does_not_judge_in_the_middle_of_the_acceptance(tmp_path):
    """Такт приходит посреди приёма (запись без номера старше срока): он не судит — замок занят, ход позже; иначе
    вернул бы файл и таблицу до того, как приём запустит задание: sshd на новом порту за закрытой таблицей."""
    clock = FakeClock()
    st, scene, _ = gw_ssh_stand(tmp_path, _scene(), clock=clock)
    asked: list[tuple[bool, list[Any]]] = []

    def meanwhile() -> None:
        clock.shift(seconds=200)
        asked.append(_aside(lambda: st.tick(TICK)))
    _hook(scene, "fw.gw_local_put", meanwhile)
    got = ssh(st).port_change(2222)
    assert asked and asked[0][0] and asked[0][1][0] is not None, "такт ждал замок или не назначил следующий взгляд"
    assert st.events.kinds() == [], "такт рассудил смену посреди приёма"
    assert scene.ops("host.sshd_port_put") == ["host.sshd_port_put"] and got.change is not None
    assert scene.file.get("ssh_port") == 2222
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")]


def test_a_busy_lock_puts_the_judgement_off(tmp_path):
    """Задание кончилось, а замок держит шаг монитора или действие — такт не ждёт его, а приходит позже."""
    st, scene, _ = _accepted(tmp_path)
    entered, release = threading.Event(), threading.Event()
    real = scene._listening

    def slow() -> tuple[int, ...]:
        # медлит только первое чтение — шаг монитора под замком модуля; чтения такта и самого теста идут сразу,
        # иначе тест ждал бы свой же срок
        if not entered.is_set():
            entered.set()
            release.wait(10)
        return real()
    scene.host.reset("host.sshd_listening").answer_with("host.sshd_listening",
                                                        scene._logged("host.sshd_listening", slow))
    t = threading.Thread(target=lambda: st.api.follow(scene.probe(table(ports=(2222,)))), daemon=True)
    t.start()
    assert entered.wait(10)
    try:
        assert st.tick(TICK) is not None, "следующий взгляд не назначен"
        assert st.events.kinds() == [] and ssh(st).port().change is not None
    finally:
        release.set()
        t.join(10)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")]


# ── 3. удача ─────────────────────────────────────────────────────────────────

def test_a_job_that_ended_ok_says_done_once_and_drops_the_change(tmp_path):
    st, scene, _ = _accepted(tmp_path)
    st.tick(TICK)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")], "исход сказан не один раз"
    assert dict(st.events.of(EVT)[0].fields) == {"before": 22, "after": 2222, "lan_addr": LAN_ADDR}
    got = ssh(st).port()
    assert (got.table, got.sshd, got.listening, got.drift, got.change) == (2222, "listening", [2222], False, None)
    followed, checks = st.api.follow(scene.probe(table(ports=(2222,))))
    assert followed is None and st.events.of(FOLLOWED) == [], "своя смена сказана как «таблица последовала за sshd»"
    assert check(checks, "ssh_port").ok is True


def test_after_done_the_own_port_is_marked_as_told(tmp_path):
    """Файл после удачи вернули на прежний порт руками — шаг монитора поправит его молча: о порте 2222 сказано."""
    st, scene, _ = _accepted(tmp_path)
    st.tick(TICK)
    scene.file["ssh_port"] = 22
    followed, _ = st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.file.get("ssh_port") == 2222
    assert followed is None and st.events.of(FOLLOWED) == [], "о своей смене порта сказано вторым словом"


# ── 4. отказ sshd ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("why", "how"), sorted(HOW.items()))
def test_every_refusal_of_the_job_returns_file_and_table_and_says_failed(tmp_path, why, how):
    scene = _scene()
    scene.job_end = ("refused", why)
    st, scene, _ = _accepted(tmp_path, scene)
    st.tick(TICK)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")]
    f = dict(st.events.of(EVT)[0].fields)
    assert (f["before"], f["after"], f["reason"]) == (22, 2222, how)
    assert "/etc/ssh/sshd_config" in str(f.get("os")), "файл остановки не назван"
    assert scene.port_writes()[3:] == [("file", 22), ("reassert", "ssh_port")], "таблица не возвращена"
    assert scene.file.get("ssh_port") == 22 and ssh(st).port().change is None


def test_a_job_out_of_time_is_slow(tmp_path):
    scene = _scene()
    scene.job_end = ("timeout", None)
    st, scene, _ = _accepted(tmp_path, scene)
    st.tick(TICK)
    assert st.events.of(EVT)[0].fields["reason"] == "slow" and scene.file.get("ssh_port") == 22


@pytest.mark.parametrize(("listening", "port", "variant"), [((22,), 22, "failed"), ((2222,), 2222, "done"),
                                                             ((), 22, "failed")], ids=["old", "new", "stopped"])
def test_a_refused_job_puts_the_table_where_sshd_listens(tmp_path, listening, port, variant):
    """Отказ задания — не «sshd на прежнем»: откатный перезапуск мог не встать; sshd на новом — смена состоялась."""
    scene = _scene()
    scene.job_end = ("refused", "sshd_restart")
    st, scene, _ = _accepted(tmp_path, scene)
    scene.listening = listening
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, variant)] and scene.file.get("ssh_port") == port


def test_a_refused_job_with_unknown_ports_touches_nothing(tmp_path):
    scene = _scene()
    scene.job_end = ("refused", "sshd_restart")
    st, scene, _ = _accepted(tmp_path, scene)
    scene.listening = None
    scene.journal.clear()
    _tick(st)
    assert st.events.kinds() == [] and scene.port_writes() == [], "файл или таблица тронуты без чтения портов"
    assert scene.file.get("ssh_port") == 2222


# ── 5. потерянный итог и перезапуск ──────────────────────────────────────────

@pytest.mark.parametrize(("listening", "variant", "port"), [((2222,), "done", 2222), ((22,), "failed", 22),
                                                            ], ids=["new", "old"])
def test_a_lost_result_is_judged_by_where_sshd_listens(tmp_path, listening, variant, port):
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown = True
    scene.listening = listening
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, variant)] and scene.file.get("ssh_port") == port
    if variant == "failed":
        assert st.events.of(EVT)[0].fields["reason"] == "interrupted"


def test_sshd_left_listening_on_nothing_is_raised_on_the_old_port_before_the_outcome(tmp_path):
    """Задание убито между остановкой и запуском sshd: новых входов на шлюз нет вовсе."""
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown, scene.listening, scene.effective = True, (), (2222,)
    st.tick(TICK)
    assert scene.port_writes()[3:] == [("file", 22), ("reassert", "ssh_port"), ("sshd", 22)]
    assert st.events.kinds() == [] and ssh(st).port().change is not None, "исход сказан, пока входа нет"
    scene.listening, scene.effective = (22,), (22,)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")] and st.events.of(EVT)[0].fields["reason"] == "interrupted"
    assert scene.ops("host.sshd_port_put") == ["host.sshd_port_put"] * 2


def test_a_dead_sshd_is_raised_a_few_times_and_then_the_outcome_is_said(tmp_path):
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown, scene.listening, scene.effective = True, (), (22,)
    for _ in range(REVIVE_TRIES):
        st.tick(TICK)
        assert st.events.kinds() == []
    scene.effective = (2222,)                    # и конфиг на новом порту: ещё одного задания после исхода быть не должно
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")] and len(scene.ops("host.sshd_port_put")) == 1 + REVIVE_TRIES
    assert st.events.of(EVT)[0].fields["reason"] == "down", "входа нет, а сказано «порт прежний»"
    assert scene.port_writes()[3:].count(("reassert", "ssh_port")) == 1, "обвязка перевыставлена на каждую попытку"


@pytest.mark.parametrize("code, said", [("busy", []), ("failed", [(EVT, "failed")])], ids=["later", "refused"])
def test_a_raise_that_was_not_accepted_waits_or_ends(tmp_path, code, said):
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown, scene.listening, scene.effective, scene.start_refusal = True, (), (22,), code
    _tick(st)
    assert st.events.kinds() == said


@pytest.mark.parametrize(("conf", "back"), [((2222,), True), ((22,), False), ((22, 2222), False)],
                         ids=["new", "old", "both"])
def test_an_interrupted_change_returns_the_config_left_on_the_new_port(tmp_path, conf, back):
    """Задание убито до перезапуска sshd: конфиг на новом порту, таблица на прежнем — первый же перезапуск sshd
    запер бы администратора на шлюзе."""
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown, scene.effective = True, conf
    st.tick(TICK)
    assert scene.port_writes()[3:] == [("file", 22), ("reassert", "ssh_port")] + [("sshd", 22)] * back
    assert st.events.kinds() == [(EVT, "failed")]


def test_a_return_of_the_config_refused_for_a_while_is_repeated(tmp_path):
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown, scene.effective, scene.start_refusal = True, (2222,), "busy"
    _tick(st)
    assert st.events.kinds() == [], "временный отказ оставил конфиг на новом порту"
    scene.start_refusal = None
    _tick(st)
    assert scene.port_writes()[-1] == ("sshd", 22) and st.events.kinds() == [(EVT, "failed")]


def test_a_config_that_cannot_be_returned_does_not_hold_the_outcome(tmp_path):
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown, scene.effective, scene.start_refusal = True, (2222,), "failed"
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "failed")] and scene.file.get("ssh_port") == 22


def test_a_lost_result_with_unknown_ports_touches_nothing(tmp_path):
    """Не узнать — не «не удалось»: файл и таблица на новом порту, запись стоит, события нет."""
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown = True
    scene.listening = None
    scene.journal.clear()
    _tick(st)
    assert st.events.kinds() == [] and scene.port_writes() == [], "таблица возвращена по незнанию"
    scene.listening = (2222,)
    _tick(st)
    assert st.events.kinds() == [(EVT, "done")]


def test_a_lost_result_while_a_job_of_the_kind_runs_waits(tmp_path):
    st, scene, _ = _accepted(tmp_path)
    scene.wait_unknown, scene.running = True, True
    assert st.tick(TICK) is not None, "следующий взгляд не назначен"
    assert st.events.kinds() == [] and ssh(st).port().change is not None


def test_a_change_without_a_job_number_is_finished_after_a_restart(tmp_path):
    """Ответ на запуск задания не пришёл — запись стоит без номера; агент перезапущен — такт на старте судит факт и
    говорит исход ровно один раз."""
    clock = FakeClock()
    scene = _scene()
    scene.start_refusal = "timeout"
    st, scene, _ = gw_ssh_stand(tmp_path, scene, clock=clock)
    with pytest.raises((ApiError, HostRefused)):
        ssh(st).port_change(2222)
    assert st.tick(TICK) is not None and st.events.kinds() == [], "молодая запись без номера рассужена"
    clock.shift(seconds=200)
    scene.listening = (2222,)
    again = restart(st, scene)
    assert ssh(again).port().change is not None, "запись не пережила перезапуск"
    again.tick(TICK)
    again.tick(TICK)
    assert again.events.kinds() == [(EVT, "done")]
    assert ssh(again).port().change is None


def test_a_malformed_record_is_dropped_once_with_a_journal_line(tmp_path, caplog):
    from awgbot.agent.gw.sshaccess.store import Store
    st, scene, _ = gw_ssh_stand(tmp_path, _scene())
    store = Store(st.kernel, clock=st.clock.clock)
    with store.tx():
        store.change_put("{not json")
    with caplog.at_level("WARNING", logger="awgbot.agent.gw.sshaccess"):
        st.tick(TICK)
        st.tick(TICK)
    assert store.change() == "" and st.events.kinds() == []
    assert sum("не по форме" in r.getMessage() for r in caplog.records) == 1


# ── 6. второй вызов и отказ приёма ───────────────────────────────────────────

def test_a_second_call_while_the_change_runs_is_busy_and_starts_nothing(tmp_path):
    st, scene, _ = _accepted(tmp_path)
    with pytest.raises(ApiError) as e:
        ssh(st).port_change(2223)
    assert (e.value.name, e.value.data) == ("busy", {"why": "job", "kind": "sshdport"})
    assert scene.ops("host.sshd_port_put") == ["host.sshd_port_put"], "второе задание запущено"
    assert scene.file.get("ssh_port") == 2222


@pytest.mark.parametrize("how", ["failed", "refused"])
def test_a_reassert_that_did_not_take_returns_the_file_and_leaves_no_record(tmp_path, how):
    scene = _scene()
    if how == "failed":
        scene.reasserts = [Reasserted(state="failed", why="nft", detail="DUMMY")]
    else:
        scene.reassert_refusal = ("busy", {"why": "applying"})
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    with pytest.raises((ApiError, HostRefused)):
        ssh(st).port_change(2222)
    assert scene.port_writes() == [("file", 2222), ("reassert", "ssh_port"), ("file", 22)]
    assert scene.file.get("ssh_port") == 22 and ssh(st).port().change is None, "запись намерения осталась"
    _tick(st)
    assert st.events.kinds() == [] and "host.sshd_port_put" not in scene.ops()


def test_a_job_that_did_not_start_returns_file_and_table_and_leaves_no_record(tmp_path):
    scene = _scene()
    scene.start_refusal = "failed"
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    with pytest.raises((ApiError, HostRefused)):
        ssh(st).port_change(2222)
    assert scene.port_writes()[3:] == [("file", 22), ("reassert", "ssh_port")]
    assert scene.file.get("ssh_port") == 22 and ssh(st).port().change is None
    _tick(st)
    assert st.events.kinds() == []


# ── доводка: адрес для проброса, срок записи от запуска, не вставший возврат ──

def test_done_without_a_known_lan_address_carries_no_address(tmp_path):
    """Обход адрес шлюза в локальной сети не узнал — поля нет: уведомление назовёт цель «шлюз:порт», а не пустоту."""
    scene = _scene()
    scene.lan_addr = None
    st, scene, _ = _accepted(tmp_path, scene)
    st.tick(TICK)
    assert dict(st.events.of(EVT)[0].fields) == {"before": 22, "after": 2222}


def test_the_grace_of_a_record_without_a_number_runs_from_the_job_start(tmp_path):
    """Перевыставление обвязки длилось долго, ответ на запуск задания не пришёл: срок записи без номера идёт от
    запуска — такт не судит смену прерванной, пока задание ещё заводится."""
    clock = FakeClock()
    scene = _scene()
    scene.start_refusal = "timeout"
    st, scene, _ = gw_ssh_stand(tmp_path, scene, clock=clock)
    _hook(scene, "fw.gw_local_put", lambda: clock.shift(seconds=150))
    with pytest.raises((ApiError, HostRefused)):
        ssh(st).port_change(2222)
    clock.shift(seconds=60)                      # от начала приёма 210 с, от запуска — 60
    assert st.tick(TICK) is not None, "следующий взгляд не назначен"
    assert st.events.kinds() == [] and scene.file.get("ssh_port") == 2222, "смена рассужена до срока от запуска"


@pytest.mark.parametrize("where", ["back", "forward"])
def test_a_return_to_the_sshd_port_that_did_not_take_is_retried_by_the_next_monitor_step(tmp_path, where, caplog):
    """Файл уже на порту sshd, таблица — нет (возврат после отказа sshd не встал; шаг вперёд не уложился в срок, и
    скрипт доставит таблицу нового порта): ближайший шаг монитора перевыставляет сразу, а не через 10 минут."""
    scene = _scene()
    if where == "back":
        scene.job_end = ("refused", "sshd_restart")
        scene.reasserts = [Reasserted(state="done"), Reasserted(state="failed", why="nft", detail="DUMMY"),
                           Reasserted(state="done")]
    else:
        scene.reasserts = [Reasserted(state="timeout", why="slow", detail="DUMMY"), Reasserted(state="done")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    with caplog.at_level("WARNING", logger="awgbot.agent.gw.sshaccess"):
        if where == "back":
            ssh(st).port_change(2222)
            st.tick(TICK)
            assert st.events.kinds() == [(EVT, "failed")]
        else:
            with pytest.raises(ApiError):
                ssh(st).port_change(2222)
    assert not any("таблица на 22" in r.getMessage() for r in caplog.records), "журнал назвал невставший возврат"
    assert scene.file.get("ssh_port") == 22
    before = len(scene.reasserted())
    st.clock.shift(minutes=1)
    st.api.follow(scene.probe(table(ports=(2222,))))
    assert len(scene.reasserted()) == before + 1, "таблица мимо sshd ждёт срока повтора"
