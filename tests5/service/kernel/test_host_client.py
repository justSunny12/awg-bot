"""Клиент службы хоста в ядре агента (`kernel/host/`): отказ одной формы, временность, ожидание задания.

Цена ошибки: отказ службы хоста приходит модулю каждый раз другой формы — модуль не отличает «занято»
от «нет программы» и либо повторяет бесполезное, либо сдаётся на временном; текст ошибки системы
попадает в код решения; ожидание задания висит дольше своего срока или выдаёт «идёт» за исход.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.kernel.host import HostRefused, api_error, later, refusal, unsettled, wait
from awgbot.core.job.model import WAIT_MAX, Job, Started
from awgbot.core.model import Ran
from awgbot.proto.client import options
from awgbot.proto.errors import ApiError, HostRefusal, RemoteError
from tests5.kit import FakeHost

JOB = "DUMMY0123456789a"


def test_a_wire_refusal_becomes_a_host_refusal_one_to_one():
    e = RemoteError("failed", {"why": "exit", "detail": "DUMMY: exit 2", "path": "/etc/awg/x.conf", "code": 2,
                               "program": "ss"}, via="core")
    assert refusal("iface.heads", e) == HostRefusal(op="iface.heads", code="failed", why="exit",
                                                    detail="DUMMY: exit 2", path="/etc/awg/x.conf"), \
        "отказ провода переведён не один в один (или влились прочие данные)"


def test_a_refusal_without_reason_has_empty_parts():
    assert refusal("unit.state", RemoteError("timeout", {}, via="core")) == HostRefusal(op="unit.state",
                                                                                         code="timeout")


def test_the_refusal_of_a_module_operation_says_it_came_from_the_host_service():
    err = api_error(HostRefusal(op="host.port_busy", code="busy", why="lock", detail="DUMMY"))
    assert isinstance(err, ApiError)
    assert (err.name, err.data) == ("unavailable", {"via": "core", "op": "host.port_busy", "code": "busy",
                                                    "why": "lock", "detail": "DUMMY"})
    with_path = api_error(HostRefusal(op="files.export", code="failed", why="read", path="/etc/awg/a.conf"))
    assert with_path.data["path"] == "/etc/awg/a.conf", "файл, названный службой хоста, потерян"


@pytest.mark.parametrize("code, why, temporary", [
    ("busy", "lock", True), ("busy", "", True),
    ("unavailable", "absent", True), ("unavailable", "connect", True), ("unavailable", "unsent", True),
    ("unavailable", "program", False), ("unavailable", "scripts", False),
    ("failed", "exit", False), ("timeout", "", False), ("denied", "class", False), ("invalid", "shape", False),
    ("limit", "file", False), ("stale", "", False),
])
def test_only_busy_and_an_absent_host_service_are_worth_a_retry(code, why, temporary):
    assert later(HostRefusal(op="x.y", code=code, why=why)) is temporary


@pytest.mark.parametrize("op, code, why, open_", [
    ("x.y", "busy", "lock", True), ("x.y", "busy", "job", True), ("x.y", "unavailable", "absent", True),
    ("x.y", "unavailable", "connect", True), ("x.y", "unavailable", "unsent", True), ("x.y", "timeout", "", True),
    ("job.wait", "timeout", "line", True), ("x.y", "unavailable", "io", True),
    ("job.wait", "unavailable", "closed", True), ("job.wait", "invalid", "unknown", True),
    ("route.provision_result", "invalid", "unknown", True),
    ("route.provision", "invalid", "unknown", False), ("unit.state", "invalid", "unknown", False),
    ("job.wait", "invalid", "shape", False), ("x.y", "failed", "exit", False), ("x.y", "denied", "class", False),
    ("x.y", "unavailable", "scripts", False), ("x.y", "unavailable", "program", False), ("x.y", "limit", "file", False),
])
def test_a_refusal_is_not_an_outcome_while_the_work_is_not_begun_or_its_end_is_not_known(op, code, why, open_):
    """Не итог — временный отказ, исход вызова не узнан, служба хоста не знает номера задания (ожидание и чтение
    итога); отказ живой службы хоста по существу — итог."""
    assert unsettled(HostRefusal(op=op, code=code, why=why)) is open_


def test_the_exception_carries_the_refusal():
    r = HostRefusal(op="unit.restart", code="failed", why="restart")
    assert HostRefused(r).refusal is r


def running() -> Job:
    return Job(id=JOB, kind="sshdport", ran=None)


def done() -> Job:
    return Job(id=JOB, kind="sshdport", ran=Ran("ok", how="done"))


def test_waiting_for_a_job_ends_with_its_outcome():
    host = FakeHost()
    host.answer("job.wait", running()).answer("job.wait", done())
    got = wait(host, Started(JOB), 60)                          # type: ignore[arg-type]
    assert got == done().ran
    asked = host.calls_of("job.wait")
    assert len(asked) == 2 and all(a["id"] == JOB for a in asked)
    assert all(0 <= a["seconds"] <= WAIT_MAX for a in asked), "одно чтение ждёт дольше предела службы хоста"


def test_a_job_past_its_term_is_a_timeout_refusal_not_an_outcome():
    """Срок вышел — исход неизвестен (`timeout`), а не «не сделано»."""
    host = FakeHost()
    host.answer("job.wait", running())
    ticks = iter(range(0, 10_000, 20))                          # каждое чтение часов — на 20 с позже
    with pytest.raises(HostRefused) as e:
        wait(host, Started(JOB), 1, monotonic=lambda: float(next(ticks)))   # type: ignore[arg-type]
    assert e.value.refusal.code == "timeout" and e.value.refusal.op == "job.wait"
    assert len(host.calls_of("job.wait")) < 10, "срок вышел, а опрос шёл дальше"


def test_a_refusal_of_the_wait_is_passed_as_is():
    host = FakeHost()
    host.refuse("job.wait", "invalid", why="unknown")
    with pytest.raises(HostRefused) as e:
        wait(host, Started(JOB), 30)                            # type: ignore[arg-type]
    assert (e.value.refusal.code, e.value.refusal.why) == ("invalid", "unknown")


# ── соединения клиента: обычные вызовы, ожидания заданий, длинные чтения ─────

class Wires:
    """Соединения клиента к подставному сокету: как у `SyncClient`, одно соединение — один вызов за раз;
    операции из `hold` стоят, пока тест не отпустит `gate`, и затем отказывают сроком."""

    def __init__(self, hold: set[str], answers: dict[str, object] | None = None,
                 refuse: dict[str, str] | None = None) -> None:
        self.hold = hold
        self.answers = dict(answers or {})
        self.refuse = dict(refuse or {})
        self.gate = threading.Event()
        self.cond = threading.Condition()
        self.inside: dict[str, int] = {}

    def conn(self, path: str, *, part: str, via: str) -> "Conn":
        return Conn(self, via)

    def until(self, method: str, n: int) -> bool:
        with self.cond:
            return self.cond.wait_for(lambda: self.inside.get(method, 0) >= n, timeout=10)


class Conn:
    def __init__(self, wires: Wires, via: str) -> None:
        self._wires = wires
        self._lock = threading.Lock()
        self.via = via

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        w = self._wires
        with self._lock:
            if method in w.hold:
                with w.cond:
                    w.inside[method] = w.inside.get(method, 0) + 1
                    w.cond.notify_all()
                w.gate.wait(timeout=30)
                raise RemoteError("timeout", {}, via=self.via)
            if method in w.refuse:
                raise RemoteError(w.refuse[method], {"why": "unknown"}, via=self.via)
            return w.answers.get(method), []


def _client(monkeypatch, wires: Wires):
    from awgbot.agent.kernel.host import client as client_mod
    monkeypatch.setattr(client_mod, "SyncClient", wires.conn)
    return client_mod.HostClient.connect("DUMMY.sock")


def _quietly(fn, *args) -> threading.Thread:
    def run() -> None:
        try:
            fn(*args)
        except HostRefused:
            pass
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_waits_for_jobs_go_by_their_own_small_pool_and_ordinary_calls_still_pass(monkeypatch):
    """Четыре ожидания заданий не занимают соединений обычных вызовов: чтение службы хоста идёт, а не
    получает `busy`; ожиданий разом — не больше их пула."""
    from awgbot.agent.kernel.host.client import CONNECTIONS, JOB_CONNECTIONS
    from awgbot.core.host import api as host_api
    from awgbot.core.job import api as job_api

    wires = Wires({"job.wait"}, answers={"host.sshd_listening": [22]})
    client = _client(monkeypatch, wires)
    jobs = client.of("job", job_api.Api)
    waits = [_quietly(jobs.wait, JOB, 10) for _ in range(CONNECTIONS)]
    try:
        assert wires.until("job.wait", JOB_CONNECTIONS)
        with options(dl=3000):                                          # за ожиданиями — `busy` за 3 с
            assert client.of("host", host_api.Api).sshd_listening() == (22,), "ожидания заданий заняли общий пул"
        assert wires.inside["job.wait"] == JOB_CONNECTIONS, "ожидания заданий вышли за свой пул"
    finally:
        wires.gate.set()
        for thread in waits:
            thread.join(timeout=10)


def test_ordinary_calls_do_not_hold_up_the_wait_for_a_job(monkeypatch):
    from awgbot.agent.kernel.host.client import CONNECTIONS
    from awgbot.core.host import api as host_api
    from awgbot.core.job import api as job_api

    wires = Wires({"host.port_busy"}, refuse={"job.wait": "invalid"})
    client = _client(monkeypatch, wires)
    busy = [_quietly(client.of("host", host_api.Api).port_busy, 2222) for _ in range(CONNECTIONS)]
    try:
        assert wires.until("host.port_busy", CONNECTIONS)
        with pytest.raises(HostRefused) as e, options(dl=3000):          # за обычными вызовами — `busy` за 3 с
            client.of("job", job_api.Api).wait(JOB, 10)
        assert e.value.refusal.code == "invalid", "ожидание задания встало за обычными вызовами"
    finally:
        wires.gate.set()
        for thread in busy:
            thread.join(timeout=10)


def test_long_reads_of_two_interfaces_go_at_once(monkeypatch):
    """Основной интерфейс и окно переезда ждут правку разом, каждый своим соединением."""
    from awgbot.agent.kernel.host.client import LONG_CONNECTIONS
    from awgbot.core.iface import api as iface_api

    wires = Wires({"iface.conf_wait"})
    client = _client(monkeypatch, wires)
    side = client.waiting("iface", iface_api.Api)
    reads = [_quietly(side.conf_wait, name, None, 10) for name in ("awg0", "awg1")]
    try:
        assert LONG_CONNECTIONS >= 2 and wires.until("iface.conf_wait", 2), "второе длинное чтение ждёт первое"
    finally:
        wires.gate.set()
        for thread in reads:
            thread.join(timeout=10)
