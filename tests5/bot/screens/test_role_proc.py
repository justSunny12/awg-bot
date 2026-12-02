"""Процесс роли стенда экранов — вход без роли: выпуск из задания, обратный порт мира, журнал роли в `caplog`, сеть
закрыта и там, смерть процесса и молчание — провалом, а не зависанием, после остановки живых процессов роли нет.

Функции, которые исполняет процесс роли, — в этом модуле (`run "tests5.bot.screens.test_role_proc:_имя"`).
"""
from __future__ import annotations

import logging
import os
import pickle
import signal
import socket
import threading
import time
from typing import Any, Iterator

import pytest

from awgbot.proto import release as own_release
from tests5.bot.screens.kit import proc, proc_child
from tests5.bot.screens.kit.proc import RoleError, RoleProc
from tests5.bot.screens.kit.proc_child import Job

HERE = __name__
LOGGER = "tests5.role"
WARM_S = 0.1                         # второй и дальнейшие запуски в воркере: предзагрузка уже сделана


class _Odd(Exception):
    """Исключение, которое pickle туда везёт, а обратно не собирает (как `HostRefused` с позиционным отказом)."""

    def __init__(self, first: str, second: str) -> None:
        super().__init__(first)
        self.second = second


def _dial(addr: str, port: int) -> Any:
    return proc_child.port("dial")(addr, port)


def _warn(text: str) -> None:
    logging.getLogger(LOGGER).warning(text)


def _outward() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
        except OSError as exc:
            return type(exc).__name__
    return "connected"


def _value_error() -> None:
    raise ValueError("DUMMY")


def _odd() -> None:
    raise _Odd("DUMMY", "second")


def _unpicklable() -> Any:
    return threading.Lock()


def _die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


def _hang() -> None:
    threading.Event().wait()


class Dialer:
    """Объект мира: набор адреса — известный отвечает, прочие отказывают, как TCP без слушателя."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def __call__(self, addr: str, port: int) -> str:
        self.calls.append((addr, port))
        if addr != "192.0.2.10":
            raise ConnectionRefusedError(f"{addr}:{port}")
        return f"conn-{port}"


@pytest.fixture
def launch() -> Iterator[Any]:
    started: list[RoleProc] = []

    def go(job: Job, ports: dict[str, Any] | None = None) -> RoleProc:
        started.append(RoleProc(job, ports))
        return started[-1]
    yield go
    for role in started:                 # сторож утечки: проверки остановки — в самих тестах
        try:
            role.stop()
        except (RoleError, AssertionError):
            pass


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_the_release_of_a_role_process_is_its_job_and_the_test_process_keeps_its_own(launch):
    mine = (own_release.VERSION, own_release.LINE)
    new = launch(Job(version="1.3.0", line="1.0.0"))
    old = launch(Job(version="1.2.3", line="1.0.0"))
    assert new.version() == ("1.3.0", "1.0.0")
    assert old.version() == ("1.2.3", "1.0.0")
    assert (own_release.VERSION, own_release.LINE) == mine, "запуск роли сменил выпуск процесса тестов"
    new.stop()
    old.stop()


def test_a_back_port_call_reaches_the_world_object_and_brings_its_exception_back(launch):
    world = Dialer()
    role = launch(Job(version="1.2.3", line="1.0.0", ports=("dial",)), {"dial": world})
    assert role.call("run", f"{HERE}:_dial", "192.0.2.10", 51820) == "conn-51820"
    with pytest.raises(ConnectionRefusedError) as refused:
        role.call("run", f"{HERE}:_dial", "192.0.2.11", 51821)
    assert world.calls == [("192.0.2.10", 51820), ("192.0.2.11", 51821)]
    assert "_dial" in "".join(refused.value.__notes__), "трасса роли не дошла"
    role.stop()


def test_a_world_port_not_named_by_the_job_is_refused_before_launch():
    with pytest.raises(AssertionError):
        RoleProc(Job(version="1.2.3", line="1.0.0", ports=("dial",)), {})


def test_role_exceptions_come_as_themselves_or_as_role_error_with_type_and_trace(launch):
    role = launch(Job(version="1.2.3", line="1.0.0"))
    with pytest.raises(ValueError, match="DUMMY") as plain:
        role.call("run", f"{HERE}:_value_error")
    assert "_value_error" in "".join(plain.value.__notes__)
    with pytest.raises(RoleError) as odd:
        role.call("run", f"{HERE}:_odd")
    assert odd.value.kind == f"{HERE}._Odd" and odd.value.text == "DUMMY" and "_odd" in odd.value.trace
    with pytest.raises((pickle.PicklingError, TypeError)):
        role.call("run", f"{HERE}:_unpicklable")
    assert role.version() == ("1.2.3", "1.0.0"), "после отказа процесс роли не отвечает"
    role.stop()


def test_a_warning_of_the_role_is_in_caplog_when_the_call_returns(launch, caplog):
    role = launch(Job(version="1.2.3", line="1.0.0"))
    role.call("run", f"{HERE}:_warn", "DUMMY role warning")
    seen = [(r.name, r.levelno, r.getMessage()) for r in caplog.records]
    assert (LOGGER, logging.WARNING, "DUMMY role warning") in seen
    role.stop()


def test_an_outward_connection_is_refused_in_the_role_and_fails_its_stop(launch):
    role = launch(Job(version="1.2.3", line="1.0.0"))
    assert role.call("run", f"{HERE}:_outward") == "OSError"
    with pytest.raises(AssertionError, match="192.0.2.1"):
        role.stop()
    assert _gone(role.pid)


def test_a_killed_role_is_a_role_error_with_its_log_tail_not_a_hang(launch):
    role = launch(Job(version="1.2.3", line="1.0.0"))
    role.call("run", f"{HERE}:_warn", "DUMMY before death")
    with pytest.raises(RoleError) as died:
        role.call("run", f"{HERE}:_die")
    assert died.value.code == -signal.SIGKILL
    assert any("DUMMY before death" in line for line in died.value.tail)
    with pytest.raises(RoleError):
        role.version()
    role.stop()                          # смерть уже названа — вторым провалом остановка её не повторяет

    other = launch(Job(version="1.2.3", line="1.0.0"))
    os.kill(other.pid, signal.SIGKILL)
    with pytest.raises(RoleError) as killed:
        other.version()
    assert killed.value.code == -signal.SIGKILL


def test_a_silent_role_fails_the_call_by_name_and_stops(launch, monkeypatch):
    monkeypatch.setattr(proc, "WAIT_S", 0.2)
    role = launch(Job(version="1.2.3", line="1.0.0"))
    with pytest.raises(RoleError, match="run"):
        role.call("run", f"{HERE}:_hang")
    role.stop()
    assert _gone(role.pid)


def test_no_role_process_lives_after_stop_or_after_its_control_channel_closes(launch):
    role = launch(Job(version="1.2.3", line="1.0.0"))
    role.version()
    role.stop()
    role.stop()
    assert not role.alive() and _gone(role.pid)

    orphan = launch(Job(version="1.2.3", line="1.0.0"))
    orphan.version()
    orphan._control.close()              # noqa: SLF001 — так канал закрывает упавший процесс тестов
    orphan._proc.join(proc.STOP_S)       # noqa: SLF001
    assert orphan._proc.exitcode == 0, "процесс роли не кончился сам"   # noqa: SLF001


def test_a_second_launch_in_the_same_worker_is_cheap(launch):
    launch(Job(version="1.2.3", line="1.0.0")).stop()      # первый в воркере может поднимать сервер запуска
    spent = []
    for _ in range(3):
        t0 = time.perf_counter()
        role = launch(Job(version="1.2.3", line="1.0.0"))
        role.version()
        spent.append(time.perf_counter() - t0)
        role.stop()
    assert min(spent) < WARM_S, f"запуск роли после первого: {spent}"
