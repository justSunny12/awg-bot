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
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest

from awgbot.agent.kernel.db import Commit
from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.kernel.sched import (FAIL_RETRY_S, MIN_WAKE_GAP_S, Daily, Every, Job, JobError, OnDemand, Period,
                                       own_jobs)
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import GRACE_CRON_S, GRACE_INTERVAL_S, KERNEL_SETTINGS, MONITOR_MINUTES
from awgbot.proto.errors import ApiError
from tests5.kit import DictConf, FakeClock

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
    """Решение — пока решения пишет этот процесс; действие над хостом — ещё и пока действия над хостом не запрещены;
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


# ── момент, который вернул ход ───────────────────────────────────────────────

def _moment_sched(run, clock: FakeClock, mono: Mono, *, wake: tuple[str, ...] = ()):
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono, clock=clock.clock)
    s.writes_by(Writes())
    s.add_all([Job("traffic.sync", OnDemand(), run, wake=wake)])
    return s


def test_the_returned_moment_is_counted_by_the_kernel_clock():
    """Часы ядра отдал тест (стенд): срок считается по ним, а не по настоящим."""
    clock, mono = FakeClock(), Mono()
    s = _moment_sched(lambda: clock.clock.after(300), clock, mono)
    s.run_now("traffic.sync")
    assert s.due() == {"traffic.sync": 300.0}, "срок момента посчитан не по часам ядра"


def test_a_reason_to_wake_during_the_run_is_not_pushed_back_by_the_returned_moment():
    """Нижний модуль закоммитил во время хода (такт его данные уже прочёл): перемену такт видит через
    промежуток, а не в момент, который вернул ход."""
    clock, mono = FakeClock(), Mono()
    s: Any = None

    def run():
        mono.now += 0.5
        s.committed(Commit("data", frozenset({"devices"})))
        return clock.clock.after(300)

    s = _moment_sched(run, clock, mono, wake=("devices",))
    s.run_now("traffic.sync")
    assert s.due() == {"traffic.sync": MIN_WAKE_GAP_S - 0.5}, "возвращённый момент отодвинул повод от коммита"


def test_a_moment_in_the_past_runs_no_sooner_than_the_gap_from_the_start_of_the_run():
    """Ход, который не справился с прошедшим сроком, возвращает его снова: не чаще раза в промежуток."""
    clock, mono = FakeClock(), Mono()
    s = _moment_sched(lambda: clock.clock.moment(clock.now() - timedelta(minutes=1)), clock, mono)
    s.run_now("traffic.sync")
    assert s.due() == {"traffic.sync": float(MIN_WAKE_GAP_S)}, "прошедший момент — запуск без паузы"


def test_a_moment_without_a_zone_is_a_failure_of_the_run_and_not_of_the_scheduler():
    clock, mono = FakeClock(), Mono()
    s = _moment_sched(lambda: "2026-01-15T12:00:00", clock, mono)
    s.run_now("traffic.sync")                     # не поднимается наружу исполнителю
    assert s.failures() == {"traffic.sync": 1} and s.due() == {"traffic.sync": float(FAIL_RETRY_S)}, \
        "момент без пояса — не сбой хода"


def test_a_moment_that_cannot_be_compared_has_passed_and_raises_nothing():
    """Срок, который нельзя прочесть или сравнить с «сейчас», не продлевает жизнь тому, что ограничивал."""
    clock = FakeClock().clock
    assert clock.passed("2026-01-15T11:00:00") is True
    assert clock.passed("DUMMY") is True
    assert clock.passed(clock.after(60)) is False


# ── долгие задачи ────────────────────────────────────────────────────────────

def test_the_restart_pause_of_a_task_is_the_lowest_again_after_a_long_run(monkeypatch):
    """Задача, которая раз в несколько дней штатно выходит, не перезапускается навсегда через минуту."""
    from awgbot.agent.kernel import schedrun
    from awgbot.agent.kernel.sched import TASK_PAUSE_S, Task

    monkeypatch.setattr(schedrun.random, "uniform", lambda a, b: 1.0)
    mono = Mono()
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono)
    pauses: list[float] = []

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:      # пауза — без настоящего ожидания
            pauses.append(float(timeout or 0))
            return self.is_set()

    s._stop = s._tasks._stop = Stop()
    lengths = iter([0.0] * 7 + [TASK_PAUSE_S[1] + 1.0, 0.0])

    def run(stop: threading.Event) -> None:
        try:
            mono.now += next(lengths)
        except StopIteration:
            stop.set()

    task = Task("peers.watch", run)
    s.tasks([task])
    s._tasks._run(task)
    assert pauses == [1, 2, 4, 8, 16, 32, 60, 1, 2], "пауза не вернулась к нижней после долгой работы"


# ── расписание по настройке ──────────────────────────────────────────────────

@dataclass(frozen=True)
class _Key:
    key: str


PERIOD = _Key("app.traffic.period")


class Removing(Engine):
    def __init__(self) -> None:
        super().__init__()
        self.removed: list[str] = []

    def remove_job(self, job_id: str) -> None:
        self.removed.append(job_id)


def _rethinking(when: dict[str, Any], *, jitter: int, network: bool = False):
    engine = Removing()
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER)
    s.add_all([Job("traffic.poll", lambda: when["now"], lambda: None, jitter=jitter, network=network,
                   rethink=(PERIOD,))])
    return s, engine


def _last(engine: Engine, name: str) -> dict[str, Any]:
    return [kw for _, _, kw in engine.added if kw.get("id") == name][-1]


def test_a_new_period_keeps_the_jitter_within_it_at_its_share_of_the_period():
    when: dict[str, Any] = {"now": Every(600)}
    s, engine = _rethinking(when, jitter=180, network=True)
    when["now"] = Every(60)
    s.setting_changed([PERIOD.key])
    got = _last(engine, "traffic.poll")
    assert (got["seconds"], got["jitter"]) == (60, 18), "сдвиг не меньше нового периода"
    when["now"] = Every(1200)
    s.setting_changed([PERIOD.key])
    got = _last(engine, "traffic.poll")
    assert (got["seconds"], got["jitter"]) == (1200, 180), "сдвиг, который период вмещает, пересчитан"


def test_a_schedule_out_of_the_contract_from_a_setting_leaves_the_previous_one():
    when: dict[str, Any] = {"now": Every(600)}
    s, engine = _rethinking(when, jitter=0)
    before = len(engine.added)
    when["now"] = Every(0)
    s.setting_changed([PERIOD.key])
    assert len(engine.added) == before and engine.removed == [], "расписание не по договору поставлено"


def test_a_change_of_the_kind_of_schedule_takes_off_the_previous_job_of_the_engine():
    when: dict[str, Any] = {"now": Every(600)}
    s, engine = _rethinking(when, jitter=0)
    when["now"] = OnDemand()
    s.setting_changed([PERIOD.key])
    assert engine.removed == ["traffic.poll"], "прежнее задание исполнителя осталось"
    when["now"] = Daily(3)
    s.setting_changed([PERIOD.key])
    assert _last(engine, "traffic.poll")["hour"] == 3 and engine.removed == ["traffic.poll"]
