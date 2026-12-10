"""Возврат службы хоста будит такт, чей повтор после сбоя ждёт из-за её пропажи.

Цена ошибки: задание службы хоста кончается, пока её перезапускают; такт, ждавший его исхода, упал на пропаже и
ждёт шага повтора (минута, затем две) — служба хоста давно отвечает, а исход и событие о нём опаздывают на этот шаг.

Клиент службы хоста — настоящий (`HostClient`) над подставными договорами: пропажа — отказ транспорта, возврат —
первый ответ любого вызова. Монотонные часы тестовые: срок повтора виден через `due()`.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.agent.kernel.sched import FAIL_RETRY_S, MIN_WAKE_GAP_S, Every, Job, OnDemand
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from awgbot.core.job.model import Job as HostJob, JobId, Started
from awgbot.core.model import Ran
from awgbot.proto.errors import RemoteError
from tests5.kit import DictConf

from . import _make
from .test_sched_retry import Engine, Mono, Writes

NAME = "routing.provision"
OTHER = "traffic.sync"
JOB = JobId("DUMMY0123456789a")


class Core:
    """Служба хоста: `down` — её нет на сокете (отказ транспорта); `done` — задание кончилось."""

    def __init__(self, why: str = "io") -> None:
        self.down = False
        self.done = False
        self.why = why
        self.name = "unavailable"
        self.waits = 0

    def make(self, module: str, api: Any, waiting: bool) -> object:
        core = self

        class Stub:
            def wait(self, id: JobId, seconds: int) -> HostJob:
                core.waits += 1
                core.check()
                return HostJob(id, "routeprov", Ran(end="ok", how="done") if core.done else None)

            def show(self) -> str:
                core.check()
                return "DUMMY"
        return Stub()

    def check(self) -> None:
        if self.down:
            raise RemoteError(self.name, {"why": self.why}, via="core")


def stand(why: str = "io", every: bool = False):
    core, mono = Core(why), Mono()
    client = HostClient(core.make, lambda: None)
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono)
    s.writes_by(Writes())
    taken: list[Ran[Any]] = []
    failing = [True]

    def tick() -> None:
        taken.append(wait(client, Started(job=JOB), 600))

    def other() -> None:
        if failing[0]:
            raise RuntimeError("DUMMY")

    s.add_all([Job(NAME, Every(300) if every else OnDemand(), tick), Job(OTHER, OnDemand(), other)])
    client.on_back(s.host_back)
    return core, mono, client, s, taken


def _due_run(s, mono: Mono, name: str = NAME) -> None:
    mono.now += s.due()[name]
    s._due.pop(name, None)
    s._later.pop(name, None)
    s.run_now(name)


def test_the_outcome_is_taken_at_once_when_the_host_is_back():
    core, mono, client, s, taken = stand()
    core.down = True
    s.run_now(NAME)
    assert s.due() == {NAME: float(FAIL_RETRY_S)}, "пропажа службы хоста — повтор своим шагом"
    mono.now += 30
    core.down, core.done = False, True
    client.of("iface", object).show()             # первый ответ после пропажи — вызов любого модуля
    assert s.due() == {NAME: 0.0}, "служба хоста вернулась, а такт ждёт шага повтора"
    _due_run(s, mono)
    assert [r.end for r in taken] == ["ok"] and s.due() == {}


def test_the_wake_after_the_return_keeps_the_gap_from_the_failed_run():
    core, mono, client, s, _ = stand()
    core.down = True
    s.run_now(NAME)
    mono.now += 0.5
    core.down = False
    client.of("iface", object).show()
    assert s.due() == {NAME: MIN_WAKE_GAP_S - 0.5}


def test_while_the_host_is_away_the_retry_keeps_its_step():
    core, mono, client, s, taken = stand(why="absent")
    core.down = True
    s.run_now(NAME)
    mono.now += 10
    try:
        client.of("iface", object).show()
    except Exception:                                # noqa: BLE001 — отказ и есть сценарий
        pass
    assert s.due() == {NAME: float(FAIL_RETRY_S - 10)}, "отказ пропавшей службы хоста разбудил такт"
    _due_run(s, mono)
    assert s.due() == {NAME: float(FAIL_RETRY_S * 2)} and taken == []


def test_a_refusal_of_a_live_host_is_its_return():
    core, mono, client, s, _ = stand()
    core.down = True
    s.run_now(NAME)
    mono.now += 5
    core.name, core.why = "busy", "job"
    try:                                             # живая служба хоста отказала иначе — это ответ
        client.of("iface", object).show()
    except Exception:                                # noqa: BLE001
        pass
    core.down = False
    assert s.due() == {NAME: 0.0}


def test_the_return_wakes_only_the_jobs_that_failed_on_the_host():
    core, mono, client, s, _ = stand()
    s.run_now(OTHER)                                 # упал сам — его повтор возврат не трогает
    core.down = True
    s.run_now(NAME)
    mono.now += 5
    core.down = False
    client.of("iface", object).show()
    assert s.due() == {NAME: 0.0, OTHER: float(FAIL_RETRY_S - 5)}


def test_the_wake_is_once_per_return():
    core, mono, client, s, _ = stand()
    core.down = True
    s.run_now(NAME)
    core.down, core.done = False, True
    client.of("iface", object).show()
    _due_run(s, mono)
    core.down = True                                 # новая пропажа без упавшего такта — будить нечего
    try:
        client.of("iface", object).show()
    except Exception:                                # noqa: BLE001
        pass
    core.down = False
    client.of("iface", object).show()
    assert s.due() == {} and core.waits == 2


def _back(client) -> None:
    client.of("iface", object).show()


def _refused(client) -> None:
    try:
        client.of("iface", object).show()
    except Exception:                                # noqa: BLE001 — отказ и есть сценарий
        pass


def test_a_blinking_host_wakes_the_job_once_per_step():
    core, mono, client, s, _ = stand()
    core.down = True
    s.run_now(NAME)
    mono.now += 5
    core.down = False
    _back(client)
    core.down = True                                 # служба хоста снова пропала до побудки
    _due_run(s, mono)                                # поднятый возвратом ход упал на пропаже
    step = s.due()[NAME]
    assert step == float(FAIL_RETRY_S * 2)
    mono.now += 5
    core.down = False
    _back(client)                                    # второй возврат на той же ступени
    assert s.due() == {NAME: step - 5}, "мигающая служба хоста поднимает такт каждый цикл"
    core.down = True
    _due_run(s, mono)                                # ступень пришла, ход снова упал на пропаже
    mono.now += 5
    core.down = False
    _back(client)
    assert s.due() == {NAME: 0.0}, "после своей ступени возврат снова будит такт"


@pytest.mark.parametrize("name,why", [("timeout", "io"), ("busy", "pool"), ("unavailable", "sshd")])
def test_a_refusal_that_does_not_show_the_host_is_not_its_return(name, why):
    core, mono, client, s, _ = stand()
    core.down = True
    s.run_now(NAME)
    mono.now += 5
    core.name, core.why = name, why
    _refused(client)
    assert s.due() == {NAME: float(FAIL_RETRY_S - 5)}, "свой отказ принят за возврат службы хоста"


def test_a_scheduled_job_failed_on_the_absence_is_not_woken_by_the_return():
    core, mono, client, s, _ = stand(every=True)
    core.down = True
    s.run_now(NAME)
    core.down = False
    _back(client)
    assert s.due() == {}, "такт с расписанием поднят возвратом"


def test_a_successful_retry_clears_the_wait_for_the_return():
    core, mono, client, s, _ = stand()
    core.down = True
    s.run_now(NAME)
    core.down = True
    core.done = True
    core.down = False
    _due_run(s, mono)                                # повтор по шагу удался, пока возврата никто не видел
    assert s.due() == {}
    core.down = True
    _refused(client)                                 # посторонняя пропажа и возврат
    core.down = False
    _back(client)
    assert s.due() == {}, "удачный ход оставил ожидание возврата"

