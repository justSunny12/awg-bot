"""Вход процесса подписывает планировщик на возврат службы хоста: такт, упавший на её пропаже, после возврата
идёт сразу, а не через шаг повтора.

Цена ошибки: подписки нет — клиент службы хоста видит её возврат, а такт, ждавший исхода задания, ждёт минуту и две.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent import main
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.sched import FAIL_RETRY_S, MIN_WAKE_GAP_S, Job, OnDemand
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.proto.errors import RemoteError
from tests5.process._agent import Journal, conf_of, until
from tests5.process.test_main_life import OTHER, _cores, _down
from tests5.process.test_main_start import _up

NAME = "traffic.host_back_probe"


class Socket:
    """Служба хоста за клиентом процесса: `down` — её нет на сокете (отказ транспорта)."""

    def __init__(self) -> None:
        self.down = True

    def make(self, module: str, api: Any, waiting: bool) -> object:
        sock = self

        class Stub:
            def __getattr__(self, name: str) -> Any:
                if name.startswith("_"):
                    raise AttributeError(name)

                def call(*args: Any, **kwargs: Any) -> Any:
                    if sock.down:
                        raise RemoteError("unavailable", {"why": "connect"}, via="core")
                    return None
                return call
        return Stub()


async def test_the_return_of_the_host_wakes_the_job_that_failed_on_its_absence(tmp_path, sockdir, monkeypatch):
    real_add = Scheduler.add_all                     # такт пробы регистрируется мимо журнала: он должен исполняться
    journal = Journal(monkeypatch)
    sock, clients = Socket(), []

    def connect(path: str, **kw: Any) -> HostClient:
        clients.append(HostClient(sock.make, lambda: None, flight=kw.get("flight")))
        return clients[-1]
    monkeypatch.setattr(main, "_greet", lambda path: None)
    monkeypatch.setattr(main.HostClient, "connect", staticmethod(connect))
    cores = _cores(monkeypatch)
    stop, task = await _up(conf_of(tmp_path, sockdir, "server", bot_uid=OTHER), journal)
    try:
        [client], [core] = clients, cores
        runs: list[str] = []

        def probe() -> None:
            runs.append("run")
            client.of("job", object).wait("DUMMY", 0)
        real_add(core.sched, [Job(NAME, OnDemand(), probe)])
        core.sched.timer().wake(NAME)
        await until(lambda: core.sched.failures().get(NAME) == 1, "сбой такта на пропаже службы хоста")
        assert core.sched.due()[NAME] > FAIL_RETRY_S - 5, "повтор после пропажи — своим шагом"
        sock.down = False
        client.of("iface", object).show()            # первый ответ вернувшейся службы хоста — вызов любого модуля
        assert core.sched.due().get(NAME, 0.0) <= MIN_WAKE_GAP_S, "возврат службы хоста не разбудил такт"
        await until(lambda: len(runs) == 2 and core.sched.due().get(NAME) is None, "повтор такта после возврата")
    finally:
        await _down(stop, task)
