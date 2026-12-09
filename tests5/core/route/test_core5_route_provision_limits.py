"""Сроки запусков шага `apt` развёртывания: обновление списков и установка вместе укладываются в
срок шага.

Цена ошибки: установка с полным сроком шага после обновления списков — шаг `apt` дольше `STEP_S`,
худшее задание дольше `PROVISION_S`, и агент объявляет исход неизвестным при живом задании.
Подставной хост пишет срок каждого запуска; задания исполняются сразу.
"""
from __future__ import annotations

from typing import Any

from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Outcome
from awgbot.core.route._res import RESOLVER_UNIT
from awgbot.core.route.model import STEP_S
from awgbot.core.route.provision import UPDATE_S, Provision

VALUES = {"CLIENT_SUBNET": "10.8.1.0/24", "CLIENT_DNS_ADDR": "10.8.1.1", "ADMIN_DNS": "10.255.53.53", "AWG_IF": "awg0"}


class _Host:
    def __init__(self) -> None:
        self.runs: list[tuple[list[str], float]] = []

    def exists(self, path: str) -> bool:
        return True

    def run(self, argv: Any, *, timeout: float, env: Any = None, ok: Any = (0,), stdin: Any = None) -> Done:
        self.runs.append((list(argv), timeout))
        if argv[0] == "systemctl":
            return Done(0, "0 unit files listed.\n", "")    # юнита нет — шаг пакета нужен
        return Done(0, "", "")


class _Jobs:
    """Задание исполняется сразу при запуске."""
    def __init__(self) -> None:
        self.done: dict[str, Outcome[Any]] = {}

    def start(self, kind: str, run: Any) -> str:
        self.done[kind] = run()
        return kind

    def result(self, job: str, kind: str) -> Outcome[Any]:
        return self.done[job]


def test_the_list_update_and_the_install_share_the_limit_of_the_package_step():
    host, jobs = _Host(), _Jobs()
    fake_host: Any = host
    fake_jobs: Any = jobs
    prov = Provision(fake_host, fake_jobs, "/opt/scripts/", values=lambda: VALUES, awg_dir="/etc/amnezia/amneziawg")
    got = prov.result(prov.start("20-40").job)
    assert got.step is None and got.ran.end == "ok", got
    assert host.runs[0][0][:2] == ["systemctl", "list-unit-files"] and RESOLVER_UNIT in host.runs[0][0]
    apt = [(argv[1], limit) for argv, limit in host.runs if argv[0] == "apt-get"]
    assert apt == [("update", UPDATE_S), ("install", STEP_S - UPDATE_S)], apt
    assert sum(limit for _, limit in apt) <= STEP_S
