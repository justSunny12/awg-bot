"""Ядро агента: договор тактов.

Цена ошибки: исключение такта снимает его с расписания или роняет
планировщик — работа молча прекращается до перезапуска; сетевой такт без
случайного сдвига — строго периодический запрос, который снаружи выглядит
маячком; два такта под одним именем — второй затирает первый; сбой уборки
одной таблицы оставляет без уборки вторую.
"""
from __future__ import annotations

import ast
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from awgbot.agent.kernel import actlog, sched, tables
from awgbot.agent.kernel.actlog import STORE_TZ, ActionLog, stamp
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import KernelError
from awgbot.agent.kernel.idem import TTL_S, DbIdem
from awgbot.agent.kernel.sched import Daily, Every, Job, JobError, Sched, check, collect, own_jobs, problem
from awgbot.proto.idem import Outcome

pytestmark = pytest.mark.unit

LOGGER = "awgbot.kernel.sched"


def _nothing() -> None:
    return None


class FakeEngine:
    """Планировщик, который только запоминает, что ему поставили."""

    def __init__(self) -> None:
        self.added: dict[str, tuple] = {}

    def add_job(self, func, trigger, **kw):
        self.added[kw["id"]] = (func, trigger, kw)


class Module:
    def __init__(self, *jobs: Job) -> None:
        self._jobs = jobs

    def jobs(self):
        return self._jobs


@pytest.fixture
def engine():
    return FakeEngine()


@pytest.fixture
def real():
    scheduler = BackgroundScheduler(timezone=STORE_TZ)
    yield scheduler
    if scheduler.running:
        scheduler.shutdown(wait=False)


# ── договор такта ────────────────────────────────────────────────────────────

def test_a_network_job_without_jitter_is_refused_at_registration(engine):
    net = Job("lists.fetch", Every(3600), _nothing, network=True)
    assert "маячком" in (problem(net) or "")
    with pytest.raises(JobError, match="lists.fetch"):
        Sched(engine).add(net)
    with pytest.raises(JobError, match="lists.fetch"):
        collect({"lists": Module(net)})
    assert engine.added == {}
    assert issubclass(JobError, KernelError) and JobError.why == "job"


def test_a_network_job_with_jitter_and_a_local_job_without_are_accepted(engine):
    s = Sched(engine)
    s.add(Job("lists.fetch", Every(3600), _nothing, network=True, jitter=600))
    s.add(Job("traffic.poll", Every(300), _nothing))
    assert s.names == ("lists.fetch", "traffic.poll")


@pytest.mark.parametrize("job, why", [
    (Job("Fetch", Every(60), _nothing), "имя"),
    (Job("lists", Every(60), _nothing), "имя"),
    (Job("lists.fetch.now", Every(60), _nothing), "имя"),
    (Job("lists.fetch", Every(0), _nothing), "период"),
    (Job("lists.fetch", Every(60), _nothing, jitter=60), "сдвиг"),
    (Job("lists.fetch", Every(60), _nothing, jitter=-1), "сдвиг"),
    (Job("lists.fetch", Daily(24), _nothing), "время суток"),
    (Job("lists.fetch", Daily(3, 60), _nothing), "время суток"),
    (Job("lists.fetch", "hourly", _nothing), "расписание"),        # type: ignore[arg-type]
    (Job("lists.fetch", Every(60), None), "обычная функция"),      # type: ignore[arg-type]
])
def test_a_job_out_of_contract_is_named(job, why):
    assert why in (problem(job) or "")
    with pytest.raises(JobError):
        check(job)


def test_a_job_is_a_plain_function_run_in_a_thread():
    async def coro() -> None:
        return None

    def gen():
        yield 1
    for fn in (coro, gen):
        assert "обычная функция" in (problem(Job("lists.fetch", Every(60), fn)) or "")


# ── сбор тактов модулей ──────────────────────────────────────────────────────

def test_jobs_are_collected_from_the_modules_in_order():
    a, b, c = (Job("users.names", Daily(4), _nothing), Job("users.expiry", Every(60), _nothing),
               Job("traffic.poll", Every(300), _nothing))
    assert collect({"users": Module(a, b), "traffic": Module(c), "empty": Module()}) == (a, b, c)


def test_a_module_cannot_name_a_job_as_anothers():
    with pytest.raises(JobError, match="чужим именем"):
        collect({"users": Module(Job("traffic.poll", Every(300), _nothing))})


def test_a_name_is_taken_once(engine):
    job = Job("users.expiry", Every(60), _nothing)
    with pytest.raises(JobError, match="занято"):
        collect({"users": Module(job, job)})
    s = Sched(engine)
    s.add(job)
    with pytest.raises(JobError, match="занято"):
        s.add(job)


# ── правило сбоя ─────────────────────────────────────────────────────────────

def test_a_failed_job_does_not_break_the_scheduler_and_runs_next_time(engine, caplog):
    runs: list[str] = []

    def flaky() -> None:
        runs.append("run")
        if len(runs) == 1:
            raise RuntimeError("нет связи")
    s = Sched(engine)
    s.add(Job("lists.fetch", Every(60), flaky))
    func = engine.added["lists.fetch"][0]
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        func()                                           # планировщик зовёт то, что ему поставили: исключения нет
    assert "такт lists.fetch: сбой" in caplog.text and "нет связи" in caplog.text
    assert s.failures() == {"lists.fetch": 1}
    func()
    assert runs == ["run", "run"] and s.failures() == {"lists.fetch": 1}


def test_the_rule_is_one_for_every_job_and_for_a_run_out_of_schedule(engine):
    def boom() -> None:
        raise ValueError("x")
    s = Sched(engine)
    s.add_all([Job("a.one", Every(60), boom), Job("b.two", Daily(3), boom)])
    for name in ("a.one", "b.two", "a.one"):
        s.run_now(name)
    assert s.failures() == {"a.one": 2, "b.two": 1}
    with pytest.raises(JobError, match="такого нет"):
        s.run_now("c.three")


def test_a_stop_of_the_process_is_not_swallowed(engine):
    def stop() -> None:
        raise KeyboardInterrupt
    s = Sched(engine)
    s.add(Job("a.one", Every(60), stop))
    with pytest.raises(KeyboardInterrupt):
        s.run_now("a.one")


def test_jobs_carry_no_handler_of_their_own_in_the_engine(engine):
    """Одно правило: опоздавшие запуски схлопываются, два запуска разом не идут."""
    s = Sched(engine)
    s.add(Job("a.fast", Every(30), _nothing))
    s.add(Job("a.slow", Every(900), _nothing, network=True, jitter=120))
    s.add(Job("a.night", Daily(3, 15), _nothing, jitter=600))
    fast, slow, night = (engine.added[n] for n in ("a.fast", "a.slow", "a.night"))
    assert fast[1:] == ("interval", {"id": "a.fast", "name": "a.fast", "coalesce": True, "max_instances": 1,
                                     "seconds": 30, "misfire_grace_time": 30})
    assert slow[1:] == ("interval", {"id": "a.slow", "name": "a.slow", "coalesce": True, "max_instances": 1,
                                     "seconds": 900, "misfire_grace_time": 120, "jitter": 120})
    assert night[1:] == ("cron", {"id": "a.night", "name": "a.night", "coalesce": True, "max_instances": 1,
                                  "hour": 3, "minute": 15, "misfire_grace_time": 3600, "jitter": 600})


# ── настоящий планировщик ────────────────────────────────────────────────────

def test_the_real_scheduler_takes_the_jobs(real):
    s = Sched(real)
    s.add(Job("a.every", Every(900), _nothing, network=True, jitter=120))
    s.add(Job("a.night", Daily(3, 15), _nothing, jitter=600))
    real.start(paused=True)
    every, night = real.get_job("a.every"), real.get_job("a.night")
    assert type(every.trigger).__name__ == "IntervalTrigger" and every.trigger.interval == timedelta(seconds=900)
    assert type(night.trigger).__name__ == "CronTrigger"
    assert (every.coalesce, every.max_instances, every.misfire_grace_time) == (True, 1, 120)


def test_the_jitter_of_an_interval_stays_within_its_bounds(real):
    Sched(real).add(Job("a.every", Every(900), _nothing, network=True, jitter=120))
    real.start(paused=True)
    trigger = real.get_job("a.every").trigger
    now = datetime.now(STORE_TZ)
    base = trigger.start_date
    fires = [trigger.get_next_fire_time(None, now) for _ in range(300)]
    assert all(base <= f <= base + timedelta(seconds=120) for f in fires), "сдвиг вышел за пределы"
    assert len({f for f in fires}) > 1, "сдвига нет — запуск строго периодический"
    after = [trigger.get_next_fire_time(base, base) for _ in range(300)]
    step = base + timedelta(seconds=900)
    assert all(step <= f <= step + timedelta(seconds=120) for f in after)


def test_the_jitter_of_a_daily_job_stays_within_its_bounds(real):
    Sched(real).add(Job("a.night", Daily(3, 15), _nothing, jitter=600))
    real.start(paused=True)
    trigger = real.get_job("a.night").trigger
    now = datetime(2026, 11, 5, 14, 5, tzinfo=STORE_TZ)
    base = datetime(2026, 11, 6, 3, 15, tzinfo=STORE_TZ)
    fires = [trigger.get_next_fire_time(None, now) for _ in range(300)]
    assert all(base <= f <= base + timedelta(seconds=600) for f in fires)
    assert len(set(fires)) > 1


def test_a_job_without_jitter_fires_exactly_on_schedule(real):
    Sched(real).add(Job("a.night", Daily(3, 15), _nothing))
    real.start(paused=True)
    trigger = real.get_job("a.night").trigger
    now = datetime(2026, 11, 5, 14, 5, tzinfo=STORE_TZ)
    assert {trigger.get_next_fire_time(None, now) for _ in range(20)} == {datetime(2026, 11, 6, 3, 15, tzinfo=STORE_TZ)}


# ── свои такты ядра ──────────────────────────────────────────────────────────

class Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 11, 5, 3, 20, tzinfo=STORE_TZ)

    def moment(self) -> datetime:
        return self.at

    def seconds(self) -> float:
        return self.at.timestamp()


@pytest.fixture
def kernel(tmp_path):
    k = Kernel(tmp_path / "k.db", busy_timeout_ms=2000)
    with k.tx(immediate=True):
        tables.ensure_services(k.conn())
    yield k
    k.close()


def _count(kernel, table: str) -> int:
    return int(kernel.conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _old_lines(kernel, clock, n: int, days: int) -> None:
    with kernel.tx() as cur:
        cur.executemany("INSERT INTO action_log (at, actor, op, outcome) VALUES (?, 'cli:root', 'x.y', 'ok')",
                        [(stamp(clock.at - timedelta(days=days)),)] * n)


def test_the_kernel_cleans_the_action_log_and_the_idem_outcomes_nightly_with_a_random_shift(kernel, engine):
    jobs = own_jobs(ActionLog(kernel), DbIdem(kernel), days=lambda: 730)
    assert [j.name for j in jobs] == ["kernel.actions_purge", "kernel.idem_purge"]
    for job in jobs:
        assert job.when == Daily(3) and job.jitter == 3600 and not job.network
        check(job, "kernel")
    assert collect({"kernel": Module(*jobs)}) == jobs
    Sched(engine).add_all(jobs)
    assert {kw["jitter"] for _, _, kw in engine.added.values()} == {3600}
    assert {trigger for _, trigger, _ in engine.added.values()} == {"cron"}


class _Queue:
    """Очередь событий, которая только считает, сколько раз её будили."""

    def __init__(self, mailed: int = 0, broken: bool = False) -> None:
        self.mailed, self.broken, self.calls = mailed, broken, []

    def escalate(self) -> int:
        self.calls.append("escalate")
        if self.broken:
            raise RuntimeError("DUMMY почта не отвечает")
        return self.mailed

    def purge(self) -> int:
        self.calls.append("purge")
        return 0


def test_with_an_event_queue_the_kernel_also_wakes_it_for_mail_and_cleans_it(kernel, engine):
    queue = _Queue()
    jobs = own_jobs(ActionLog(kernel), DbIdem(kernel), queue, days=lambda: 730)
    assert [j.name for j in jobs] == ["kernel.actions_purge", "kernel.idem_purge", "kernel.events_escalate",
                                      "kernel.events_purge"]
    by = {j.name: j for j in jobs}
    wake = by["kernel.events_escalate"]
    assert wake.when == Every(60) and wake.jitter == 10 and not wake.network
    assert by["kernel.events_purge"].when == Daily(3) and by["kernel.events_purge"].jitter == 3600
    for job in jobs:
        check(job, "kernel")
    s = Sched(engine)
    s.add_all(jobs)
    assert engine.added["kernel.events_escalate"][1] == "interval"
    assert engine.added["kernel.events_escalate"][2]["seconds"] == 60
    s.run_now("kernel.events_escalate")
    s.run_now("kernel.events_purge")
    assert queue.calls == ["escalate", "purge"] and s.failures() == {}


def test_the_mail_tick_says_how_many_letters_went_and_a_failing_queue_does_not_stop_the_schedule(kernel, engine, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    s = Sched(engine)
    s.add_all(own_jobs(ActionLog(kernel), DbIdem(kernel), _Queue(mailed=2), days=lambda: 730))
    s.run_now("kernel.events_escalate")
    assert any(r.getMessage().endswith("— 2") for r in caplog.records), [r.getMessage() for r in caplog.records]
    broken = Sched(FakeEngine())
    broken.add_all(own_jobs(ActionLog(kernel), DbIdem(kernel), _Queue(broken=True), days=lambda: 730))
    broken.run_now("kernel.events_escalate")
    broken.run_now("kernel.events_escalate")
    assert broken.failures() == {"kernel.events_escalate": 2}, "сбой такта не посчитан или унёс расписание"


def test_the_cleanup_removes_what_is_past_its_term(kernel, engine):
    clock = Clock()
    journal, idem = ActionLog(kernel, clock=clock.moment), DbIdem(kernel, clock=clock.seconds)
    _old_lines(kernel, clock, 5, days=800)
    _old_lines(kernel, clock, 3, days=10)
    idem.begin("bot", "old", "p")
    idem.finish("bot", "old", Outcome(result=1))
    clock.at += timedelta(seconds=TTL_S)
    idem.begin("bot", "fresh", "p")
    idem.finish("bot", "fresh", Outcome(result=2))
    s = Sched(engine)
    s.add_all(own_jobs(journal, idem, days=lambda: 730))
    for name in s.names:
        s.run_now(name)
    assert s.failures() == {}
    assert (_count(kernel, "action_log"), _count(kernel, "kernel_idem")) == (3, 1)


def test_the_term_is_read_at_every_run(kernel, engine):
    clock = Clock()
    term = [730]
    journal = ActionLog(kernel, clock=clock.moment)
    _old_lines(kernel, clock, 4, days=100)
    s = Sched(engine)
    s.add_all(own_jobs(journal, DbIdem(kernel), days=lambda: term[0]))
    s.run_now("kernel.actions_purge")
    assert _count(kernel, "action_log") == 4
    term[0] = 30                                        # настройку поправили — перезапуск не нужен
    s.run_now("kernel.actions_purge")
    assert _count(kernel, "action_log") == 0


def test_a_failed_cleanup_of_one_table_does_not_stop_the_other(kernel, engine, caplog):
    clock = Clock()
    idem = DbIdem(kernel, clock=clock.seconds)
    idem.begin("bot", "old", "p")
    idem.finish("bot", "old", Outcome(result=1))
    clock.at += timedelta(seconds=TTL_S)

    def broken_setting() -> int:
        raise OSError("настройки не прочитаны")
    s = Sched(engine)
    s.add_all(own_jobs(ActionLog(kernel), idem, days=broken_setting))
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        for name in s.names:
            s.run_now(name)
    assert s.failures() == {"kernel.actions_purge": 1}
    assert "такт kernel.actions_purge: сбой" in caplog.text
    assert _count(kernel, "kernel_idem") == 0


# ── что модуль расписания не тянет ───────────────────────────────────────────

def test_the_module_does_not_import_the_scheduler_library_or_the_former_jobs():
    tree = ast.parse(Path(sched.__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {("." * n.level) + (n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported == {"__future__", "inspect", "logging", "re", "threading", "dataclasses", "typing",
                        ".actlog", ".errors", ".idem"}
    assert actlog.ACTION_LOG_MAX > 0
