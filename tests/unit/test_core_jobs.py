"""core: задания (`core/os/jobs.py` — реестр, `core/job/` — чтения `job.wait`,
`job.running`) и права классов клиентов на них.

Задание — работа дольше класса «скрипт» (скрипт зоны с подъёмом гостя, apt)
в своём потоке: операция отвечает номером сразу, итог отдаёт `job.wait`.
Реестр проверяется сам по себе (работа — функцией теста, часы — подменой),
провод — через собранный core над подставным хостом.

Цена ошибки:
- два прогона скрипта зоны или apt одновременно — зона собрана наполовину
  двумя скриптами, dpkg под замком второго; «занято» не названо `busy` —
  процесс открытия принимает его за отказ и срывает переезд;
- исключение в работе уронило поток без итога — `job.wait` отвечает «идёт»
  вечно, процесс открытия висит до срока юнита;
- `job.wait` не ждёт итога (или ждёт дольше класса) — опрос крутится
  вхолостую либо ответ не успевает уйти до срока вызова;
- итоги не забываются — память core растёт с каждым переездом; номер
  угадываем — чужой клиент читает чужой итог;
- `job.wait` открыт гостю или терминалу, `job.running` — процессу
  открытия — граница песочницы резерва шире нужного.
"""
from __future__ import annotations

import threading
import time
import types

import pytest

from awgbot.core.job import api as job_api
from awgbot.core.job.model import JOB_ID, WAIT_MAX, Job
from awgbot.core.link.model import Script
from awgbot.core.os import jobs as J
from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Jobs
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from awgbot.common import timeouts
from tests.corekit import SCRIPTS, FakeHost, core_over

pytestmark = pytest.mark.unit


# ── обвязка ──────────────────────────────────────────────────────────────────

class _Clock:
    """Часы реестра: время идёт только по слову теста (и по ожиданию `_Cond`)."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _Cond:
    """Условная переменная реестра, у которой ожидание — сдвиг подставных
    часов: видно, сколько реестр собрался ждать, без настоящего ожидания."""

    def __init__(self, real: threading.Condition, clock: _Clock) -> None:
        self._real, self._clock = real, clock
        self.waits: list[float] = []

    def __enter__(self):
        return self._real.__enter__()

    def __exit__(self, *exc):
        return self._real.__exit__(*exc)

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        self._clock.now += timeout
        return False

    def notify_all(self) -> None:
        self._real.notify_all()


class _InPlace:
    """Поток, который исполняет работу в месте вызова `start()`."""

    def __init__(self, target, args=(), name=None, daemon=None) -> None:
        self._target, self._args = target, args

    def start(self) -> None:
        self._target(*self._args)


@pytest.fixture()
def in_place(monkeypatch):
    """Работа задания — синхронно: итог готов к возврату из `start`."""
    monkeypatch.setattr(J, "threading", types.SimpleNamespace(Thread=_InPlace, Lock=threading.Lock,
                                                              Condition=threading.Condition))


def _ok(how: str = "готово", out: str = "вывод"):
    return lambda: Script(True, how, out)


# ── реестр: норма ────────────────────────────────────────────────────────────

def test_a_job_runs_in_its_own_thread_and_its_result_is_read_by_wait():
    """Работа идёт не в потоке вызывающего: операция отвечает номером сразу,
    а итог читается ожиданием."""
    jobs = Jobs()
    seen = []
    jid = jobs.start("zone", lambda: (seen.append(threading.current_thread().name), Script(True, "take: ok", "a\nb"))[1])
    got = jobs.wait(jid, 5)
    assert got == Job(jid, "zone", True, True, "take: ok", "a\nb"), got
    assert seen and seen[0] != threading.current_thread().name, "работа исполнена в потоке вызывающего"


def test_job_numbers_are_random_hex_of_the_agreed_length(in_place):
    """Номер — 16 знаков hex, у каждого задания свой: по номеру соседа чужой
    итог не угадать."""
    jobs = Jobs()
    ids = {jobs.start(f"k{i}", _ok()) for i in range(20)}
    assert len(ids) == 20, "номера повторились"
    assert all(len(i) == JOB_ID == 16 and int(i, 16) >= 0 for i in ids), ids


def test_a_second_job_of_the_same_kind_is_busy_while_the_first_runs():
    """Скрипт зоны и apt не терпят параллельных прогонов: второе задание того
    же вида — `busy{why: job, kind}`, задание другого вида — идёт рядом; после
    итога первого вид снова свободен."""
    jobs = Jobs()
    go = threading.Event()
    first = jobs.start("zone", lambda: (go.wait(5), Script(True, "", ""))[1])
    with pytest.raises(ApiError) as ei:
        jobs.start("zone", _ok())
    assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "zone"}), ei.value
    other = jobs.start("apt", _ok())
    assert jobs.wait(other, 5).done, "задание другого вида не пошло рядом"
    assert [j.id for j in jobs.running()] == [first], jobs.running()
    go.set()
    assert jobs.wait(first, 5).ok
    again = jobs.start("zone", _ok())
    assert jobs.wait(again, 5).done and again != first


def test_running_lists_only_the_jobs_without_a_result(in_place):
    jobs = Jobs()
    jobs.start("apt", _ok())
    assert jobs.running() == (), "задание с итогом названо идущим"


# ── реестр: отказы работы ────────────────────────────────────────────────────

def test_an_api_error_in_the_work_is_a_failed_result_with_its_name_and_tail(in_place):
    """Скрипт отказал словом core (срок, нет программы) — итог «не удалось» с
    именем отказа и хвостом, а не упавший поток и вечное «идёт»."""
    jobs = Jobs()

    def boom():
        raise ApiError("failed", {"cmd": "reserve-zone-setup.sh", "why": "timeout", "tail": "ждал veth"})
    got = jobs.wait(jobs.start("zone", boom), 0)
    assert (got.done, got.ok, got.how, got.out) == (True, False, "failed", "ждал veth"), got

    def no_tail():
        raise ApiError("unavailable", {"why": "scripts"})
    got = jobs.wait(jobs.start("zone", no_tail), 0)
    assert (got.ok, got.how, got.out) == (False, "unavailable", "scripts"), got


def test_any_other_exception_is_a_failed_result_in_words_and_the_kind_is_free_again(in_place, caplog):
    jobs = Jobs()

    def boom():
        raise RuntimeError("сломалось посреди")
    got = jobs.wait(jobs.start("apt", boom), 0)
    assert (got.done, got.ok, got.how, got.out) == (True, False, "error", "сломалось посреди"), got
    assert jobs.wait(jobs.start("apt", _ok()), 0).ok, "вид остался занятым после упавшей работы"
    assert any("сбой" in r.getMessage() for r in caplog.records if r.name == "awgbot.core"), "сбой не в журнале core"


def test_a_long_output_and_result_line_are_clipped_to_the_contract(in_place):
    """Итог уходит по проводу: хвост вывода — не больше OUT_MAX, строка-итог —
    не больше 64 знаков; иначе core отказал бы собственным ответом."""
    from awgbot.core.job.model import OUT_MAX
    jobs = Jobs()
    got = jobs.wait(jobs.start("zone", lambda: Script(True, "и" * 100, "x" * (OUT_MAX + 50) + "конец")), 0)
    assert len(got.how) == 64 and len(got.out) == OUT_MAX and got.out.endswith("конец"), (len(got.how), len(got.out))


# ── реестр: ожидание ─────────────────────────────────────────────────────────

def test_wait_for_a_running_job_with_zero_seconds_answers_running_at_once():
    jobs = Jobs()
    go = threading.Event()
    jid = jobs.start("zone", lambda: (go.wait(5), Script(True, "x", "y"))[1])
    try:
        t0 = time.monotonic()
        got = jobs.wait(jid, 0)
        assert time.monotonic() - t0 < 1.0, "ожидание с нулём секунд ждало"
        assert (got.done, got.ok, got.how, got.out) == (False, False, "", ""), got
    finally:
        go.set()


def test_wait_wakes_up_on_the_result_not_at_the_end_of_its_seconds():
    """Ожидание на условной переменной: итог пришёл — ответ сразу, а не через
    названные секунды (иначе каждый шаг опроса стоит полный срок)."""
    jobs = Jobs()
    go = threading.Event()
    jid = jobs.start("zone", lambda: (go.wait(5), Script(True, "take: ok", ""))[1])
    threading.Timer(0.2, go.set).start()
    t0 = time.monotonic()
    got = jobs.wait(jid, 20)
    took = time.monotonic() - t0
    assert got.done and got.ok, got
    assert took < 5.0, f"ожидание не проснулось на итоге: {took:.1f} с"


@pytest.mark.parametrize("asked, waited", [(7, [7.0]), (WAIT_MAX, [float(WAIT_MAX)]), (1000, [float(WAIT_MAX)])],
                         ids=["seven", "max", "over-max"])
def test_wait_never_waits_longer_than_its_class(asked, waited):
    """Чтение класса «применение»: ответ «идёт» обязан уйти до срока вызова —
    просьба ждать дольше WAIT_MAX ждёт WAIT_MAX."""
    clock = _Clock()
    jobs = Jobs(clock=clock)
    go = threading.Event()
    jid = jobs.start("zone", lambda: (go.wait(5), Script(True, "", ""))[1])
    cond = _Cond(jobs._cond, clock)
    jobs._cond = cond
    try:
        got = jobs.wait(jid, asked)
    finally:
        go.set()
    assert not got.done and cond.waits == waited, cond.waits


def test_an_unknown_number_is_invalid():
    with pytest.raises(ApiError) as ei:
        Jobs().wait("0" * 16, 0)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "id", "why": "unknown"}), ei.value


# ── реестр: срок хранения ────────────────────────────────────────────────────

def test_a_result_older_than_an_hour_is_unknown_to_wait(in_place):
    """Договор `job.wait`: итог старше часа — `invalid{id: unknown}`. Иначе
    итог живёт, пока не начнут следующее задание, — а на резерве его могут не
    начинать неделями."""
    clock = _Clock()
    jobs = Jobs(clock=clock)
    jid = jobs.start("zone", _ok())
    clock.now += J.KEEP_S - 1
    assert jobs.wait(jid, 0).done, "итог забыт раньше часа"
    clock.now += 2
    with pytest.raises(ApiError) as ei:
        jobs.wait(jid, 0)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "id", "why": "unknown"}), ei.value


def test_a_result_older_than_an_hour_is_swept_by_the_next_start(in_place):
    clock = _Clock()
    jobs = Jobs(clock=clock)
    old = jobs.start("zone", _ok())
    clock.now += J.KEEP_S + 1
    jobs.start("apt", _ok())
    assert old not in jobs._jobs, "итог старше часа пережил следующее задание"


def test_only_max_kept_results_are_kept_and_the_oldest_go_first(in_place):
    """Итогов в памяти не больше MAX_KEPT: самые старые забываются раньше часа,
    свежие остаются."""
    clock = _Clock()
    jobs = Jobs(clock=clock)
    ids = []
    for _ in range(J.MAX_KEPT + 2):
        clock.now += 1
        ids.append(jobs.start("zone", _ok()))
    with pytest.raises(ApiError):
        jobs.wait(ids[0], 0)
    assert jobs.wait(ids[2], 0).done and jobs.wait(ids[-1], 0).done
    assert len(jobs._jobs) <= J.MAX_KEPT + 1, len(jobs._jobs)


# ── провод и права классов ───────────────────────────────────────────────────

def _link(tmp_path, host, client="agent"):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


def test_operation_kinds_and_time_classes():
    """`job.wait` — чтение класса «применение» (ждёт до WAIT_MAX и успевает
    ответить), `job.running` — простое чтение."""
    ops = ops_of(job_api.Api, "job")
    assert set(ops) == {"wait", "running"}
    assert {kind_of(f) for f in ops.values()} == {"read"}
    assert time_ms(ops["wait"]) == timeouts.CLASS_MS["apply"] and WAIT_MAX * 1000 < timeouts.CLASS_MS["apply"]


def test_wait_over_the_wire_reads_the_result_of_a_zone_job(tmp_path):
    """Сквозь провод: задание пакетов зоны начато, `job.wait` отдаёт его итог."""
    host = FakeHost(scripts=(SCRIPTS,))
    host.on(("apt-get",), Done(0, "ok", ""))
    ip = _link(tmp_path, host)
    from awgbot.core.zone import api as zone_api
    started = remote(zone_api.Api, "zone", ip).install_tools(("dnsmasq",))
    got = remote(job_api.Api, "job", ip).wait(started.job, 5)
    assert got.done and got.ok and got.kind == "apt", got


def test_wait_over_the_wire_refuses_an_unknown_number_and_too_many_seconds(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    ip = _link(tmp_path, host)
    with pytest.raises(RemoteError) as ei:
        ip.call("job.wait", {"id": "0123456789abcdef", "seconds": 0})
    assert ei.value.name == "invalid" and "unknown" in str(ei.value.data), ei.value
    with pytest.raises(RemoteError) as ei:
        ip.call("job.wait", {"id": "0123456789abcdef", "seconds": WAIT_MAX + 1})
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max"), ei.value
    with pytest.raises(ValueError, match="above_max"):
        remote(job_api.Api, "job", ip).wait("0123456789abcdef", WAIT_MAX + 1)


@pytest.mark.parametrize("client, wait, running", [("agent", True, True), ("open", True, False),
                                                   ("cli", False, False), ("guest", False, False)])
def test_job_reads_are_open_only_to_their_classes(tmp_path, client, wait, running):
    """`job.wait` — агенту и процессу открытия (он ждёт подъёма клона);
    `job.running` — только агенту; терминалу и гостю — ни то, ни другое:
    чужому классу операции нет так же, как несуществующей."""
    ip = _link(tmp_path, FakeHost(scripts=(SCRIPTS,)), client)
    seen = {}
    for op, params in (("job.wait", {"id": "0123456789abcdef", "seconds": 0}), ("job.running", {})):
        try:
            ip.call(op, params)
            seen[op] = True
        except RemoteError as e:
            seen[op] = e.name != "unknown_op"
    assert seen == {"job.wait": wait, "job.running": running}, seen
