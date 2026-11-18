"""Планировщик ядра (`kernel/sched.py`): регистрация по договору, сбой, пропуск по положению
сервера, один запуск за раз, «разбудить такт» коммитом нижнего.

Исполнитель расписания — подставной `Engine`: он только запоминает, что зарегистрировано, а
запуск по расписанию тест делает сам, вызывая зарегистрированную функцию.

Цена ошибки: сетевой такт без сдвига стучится наружу строго периодически (маячок); упавший такт
снимает расписание; такт-решение пишет на сервере, решения которого пишет второй; два запуска одного
такта одновременно делают одно действие дважды; такт верхнего не узнаёт о записи нижнего.
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from awgbot.agent.kernel.db import Commit
from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.kernel.sched import (MIN_WAKE_GAP_S, Daily, Every, Job, JobError, OnDemand, Period, Scheduler,
                                       own_jobs)
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import GRACE_CRON_S, GRACE_INTERVAL_S, KERNEL_SETTINGS, MONITOR_MINUTES
from awgbot.proto.errors import ApiError
from tests5.kit import DictConf

from . import _make


class Engine:
    def __init__(self) -> None:
        self.added: list[tuple[Any, str, dict[str, Any]]] = []

    def add_job(self, func, trigger: str, **kw: Any) -> Any:
        self.added.append((func, trigger, kw))
        return object()


class Writes:
    def __init__(self, here: bool = True, barred: bool = False, broken: bool = False) -> None:
        self._here, self._barred, self._broken = here, barred, broken

    def here(self) -> bool:
        if self._broken:
            raise ApiError("unavailable", {"why": "DUMMY"})
        return self._here

    def barred(self) -> bool:
        return self._barred

    def held(self) -> ApiError:
        return ApiError("failed", {"why": "away"})


def make(*jobs: Job, writes: Writes | None = None):
    engine = Engine()
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER,
                    key_owners={d.key: "settings" for d in KERNEL_SETTINGS})      # ключи ядра объявляет `settings`
    s.writes_by(writes or Writes())
    s.add_all(jobs)
    return s, engine


def fire(engine: Engine, name_hint: int = 0) -> None:
    """Запуск по расписанию — так, как его делает исполнитель."""
    engine.added[name_hint][0]()


@pytest.mark.parametrize("bad", [
    Job("traffic", Every(60), lambda: None),
    Job("traffic.Poll", Every(60), lambda: None),
    Job("traffic.poll", Every(60), lambda: None, network=True),
])
def test_a_job_out_of_the_contract_is_refused_at_registration(bad):
    with pytest.raises(JobError):
        make(bad)


@pytest.mark.parametrize("wake", [("traffic",), ("subscription",)])
def test_wake_must_name_a_module_below(wake):
    with pytest.raises(AssemblyError):
        make(Job("traffic.sync", OnDemand(), lambda: None, wake=wake))


def test_a_network_job_is_shifted_by_its_jitter_and_a_local_one_is_not():
    _, engine = make(Job("updates.check", Every(3600), lambda: None, network=True, jitter=300),
                     Job("traffic.poll", Every(60), lambda: None))
    jitters = sorted((kw.get("jitter") or 0) for _, _, kw in engine.added)
    assert jitters == [0, 300], "сетевой такт без сдвига или местный со сдвигом"


def test_a_failed_job_does_not_break_the_scheduler_and_runs_next_time():
    runs: list[int] = []

    def flaky() -> None:
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("DUMMY")

    _, engine = make(Job("traffic.poll", Every(60), flaky))
    fire(engine)
    fire(engine)
    assert runs == [1, 1], "после сбоя такт больше не идёт"


def test_a_held_write_in_a_job_is_a_skip_not_a_failure():
    def held() -> None:
        raise WriteHeld()

    _, engine = make(Job("traffic.poll", Every(60), held))
    fire(engine)                                   # не поднимается наружу исполнителю


@pytest.mark.parametrize("acts, writes, runs", [
    ("decision", Writes(here=False), False),
    ("decision", Writes(barred=True), True),
    ("host", Writes(barred=True), False),
    ("host", Writes(here=False), False),
    ("host", Writes(broken=True), False),
    ("decision", Writes(broken=True), False),
    ("", Writes(here=False, barred=True), True),
])
def test_decisions_and_host_actions_wait_for_the_position_of_the_server(acts, writes, runs):
    """Решение — пока решения пишет этот процесс; действие над хостом — ещё и пока не лишён кворума;
    порт не ответил — пропуск («не узнал» — не «можно»)."""
    ran: list[int] = []
    _, engine = make(Job("migration.watch", Every(20), lambda: ran.append(1), acts=acts), writes=writes)
    fire(engine)
    assert bool(ran) is runs


def test_one_run_at_a_time_and_a_wake_during_the_run_gives_one_more_after_it():
    gate, inside, second = threading.Event(), threading.Event(), threading.Event()
    runs: list[int] = []

    def slow() -> None:
        runs.append(1)
        if len(runs) == 1:
            inside.set()
            gate.wait(timeout=10)
        else:
            second.set()

    s, engine = make(Job("traffic.poll", Every(60), slow))
    s.start()
    try:
        first = threading.Thread(target=lambda: fire(engine))
        first.start()
        assert inside.wait(timeout=10)
        fire(engine)                               # опоздавший запуск того же такта во время хода
        assert runs == [1], "два запуска одного такта одновременно"
        s.timer().wake("traffic.poll")
        gate.set()
        first.join(timeout=10)
        assert second.wait(timeout=10), "разбуженный во время хода не исполнен после него"
    finally:
        gate.set()
        s.stop()


def test_a_commit_of_a_module_below_wakes_the_job():
    woke = threading.Event()
    s, _ = make(Job("traffic.sync", OnDemand(), lambda: woke.set(), wake=("devices",)))
    s.start()
    try:
        s.committed(Commit("data", frozenset({"devices"})))
        assert woke.wait(timeout=10), "коммит нижнего не разбудил такт"
    finally:
        s.stop()


def test_a_change_of_a_module_setting_wakes_like_its_commit():
    woke = threading.Event()
    s, _ = make(Job("traffic.sync", OnDemand(), lambda: woke.set(), wake=("settings",)))
    s.start()
    try:
        s.setting_changed(["app.scheduler.monitor_minutes"])          # настройка, которую объявляет `settings`
        assert woke.wait(timeout=10), "правка настройки нижнего не разбудила такт"
    finally:
        s.stop()


# ── Timer: один на процесс ───────────────────────────────────────────────────

def test_the_timer_refuses_only_a_job_that_is_not_registered():
    s, _ = make(Job("traffic.poll", OnDemand(), lambda: None), Job("devices.sweep", OnDemand(), lambda: None))
    timer = s.timer()
    timer.wake("devices.sweep")                    # такт другого модуля: один Timer на процесс модуля не знает
    timer.after("traffic.poll", 30)
    timer.cancel("traffic.poll")
    for ask in (lambda: timer.wake("traffic.nosuch"), lambda: timer.after("traffic.nosuch", 1),
                lambda: timer.cancel("traffic.nosuch")):
        with pytest.raises(JobError):
            ask()


# ── «разбудить такт»: поводы схлопываются ───────────────────────────────────

class Mono:
    """Монотонные часы теста."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_reasons_to_wake_within_the_gap_fold_into_one_run_after_it():
    mono = Mono()
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono)
    s.writes_by(Writes())
    s.add_all([Job("traffic.sync", OnDemand(), lambda: None, wake=("devices",))])
    commit = Commit("data", frozenset({"devices"}))
    s.run_now("traffic.sync")                      # такт только что шёл
    mono.now += 0.5
    s.committed(commit)
    s.committed(commit)
    assert s.due() == {"traffic.sync": MIN_WAKE_GAP_S - 0.5}, "повод вскоре после запуска — не по истечении промежутка"
    mono.now += 1.0
    s.committed(commit)
    assert s.due() == {"traffic.sync": MIN_WAKE_GAP_S - 1.5}, "новый повод отодвинул или удвоил ждущий запуск"


def test_a_job_that_has_not_run_for_long_is_woken_at_once_and_once():
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=Mono())
    s.add_all([Job("traffic.sync", OnDemand(), lambda: None, wake=("devices",))])
    for _ in range(3):
        s.committed(Commit("data", frozenset({"devices"})))
    assert s.due() == {"traffic.sync": 0.0}, "такт, не шедший с начала процесса, ждёт промежутка или разбужен трижды"


def test_counters_wake_only_jobs_that_asked_for_them_and_a_commit_without_owner_wakes_all():
    s, _ = make(Job("traffic.sync", OnDemand(), lambda: None, wake=("devices",)),
                Job("traffic.count", OnDemand(), lambda: None, wake=("devices",), wake_counters=True),
                Job("traffic.idle", OnDemand(), lambda: None))
    s.committed(Commit("counters", frozenset({"devices"})))
    assert set(s.due()) == {"traffic.count"}
    s.committed(Commit("data", frozenset()))
    assert set(s.due()) == {"traffic.count", "traffic.sync"}, "запись неизвестно кого разбудила не всех с wake"


def test_a_setting_of_another_module_does_not_wake():
    s, _ = make(Job("traffic.sync", OnDemand(), lambda: None, wake=("devices",)))
    s.setting_changed(["app.scheduler.monitor_minutes"])          # ключ `settings`, а такт ждёт `devices`
    s.setting_changed(["nosuch.key"])                              # ключ без владельца
    assert s.due() == {}


# ── что планировщику называет вход процесса ──────────────────────────────────

def test_jobs_of_the_monitor_period_go_in_layer_order_one_after_another():
    ran: list[str] = []
    jobs = [Job(f"{m}.watch", Period("monitor"), lambda m=m: ran.append(m)) for m in ("routing", "health", "peers")]
    _, engine = make(*jobs)
    monitor = [(fn, kw) for fn, trigger, kw in engine.added if kw.get("id") == "kernel.monitor"]
    assert monitor and monitor[-1][1]["seconds"] == 180 and monitor[-1][1]["jitter"] >= 1, \
        "период monitor не 3 мин со сдвигом"
    monitor[-1][0]()
    assert ran == ["health", "peers", "routing"], "такты периода не в порядке слоёв"


def test_the_allowed_lateness_comes_from_the_settings_and_a_must_run_job_has_none():
    conf = DictConf(KERNEL_SETTINGS, {"app.misfire_grace.interval_seconds": 30, "app.misfire_grace.cron_seconds": 900})
    engine = Engine()
    s = Scheduler(engine, conf, grace_every=GRACE_INTERVAL_S, grace_cron=GRACE_CRON_S, monitor=MONITOR_MINUTES)
    s.add_all([Job("traffic.poll", Every(60), lambda: None), Job("backups.monthly", Daily(3), lambda: None),
               Job("backups.copy", Daily(4), lambda: None, late="run")])
    grace = {kw["id"]: kw["misfire_grace_time"] for _, _, kw in engine.added}
    assert grace == {"traffic.poll": 30, "backups.monthly": 900, "backups.copy": None}


def test_a_job_of_another_role_is_not_registered():
    engine = Engine()
    s = Scheduler(engine, DictConf(KERNEL_SETTINGS), role="gateway")
    s.add_all([Job("traffic.poll", Every(60), lambda: None, roles=frozenset({"server"})),
               Job("health.probe", Every(60), lambda: None)])
    assert s.names == ("health.probe",)


@pytest.mark.parametrize("histories, have", [(None, False), (lambda: 0, True)])
def test_the_kernel_history_purge_is_there_only_when_the_entry_names_it(histories, have):
    class Purge:
        def purge(self, *a, **kw) -> int:
            return 0

        def escalate(self) -> int:
            return 0

    names = [j.name for j in own_jobs(Purge(), Purge(), Purge(), days=lambda: 30, histories=histories)]
    assert ("kernel.history_purge" in names) is have
    assert {"kernel.actions_purge", "kernel.idem_purge", "kernel.events_escalate", "kernel.events_purge"} <= set(names)
    s, _ = make(*own_jobs(Purge(), Purge(), Purge(), days=lambda: 30, histories=histories))
    assert set(s.names) == set(names), "свои такты ядра не проходят регистрацию"
