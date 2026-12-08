"""build.py — сборка модуля sshaccess (сервер; на шлюзе договор исполняет сторона `gw.sshaccess`; как его собирает
роль — `roles/server.py`).

Исполнение порта нижнего: `firewall.Sshd` — `serves.Sshd`.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `host.sshd_listening`,
  `sshd_owner`, `port_busy`, запуск `sshd_port_put`, ожидание задания до `PORT_PUT_S` и
  `port_put_result`, `job.running`; у `Core` есть `monotonic` — часы срока ожидания задания; тестам — по
  протоколу `_host.Host`);
- `firewall` — половина договора `firewall.Inbound`: порт таблицы (`filter().ssh_port`), включён ли
  фильтр (`enabled`), смена порта таблицы (`ssh_port_put`).

Модуль объявляет ядру: такт `sshaccess.drift` (период `monitor`, будится коммитом и правкой настроек
`firewall`), такт `sshaccess.change` (`OnStart` и побудка приёма смены порта: доводит запись до одного
исхода, в том числе после перезапуска агента), логическое имя «уже сказано» `sshaccess.drift_told`. Шагов
старта и замечаний нет. Ключи состояния — `st_sshaccess` (`ssh_port_drift_seen`, `port_change`). Исполнение
порта `firewall.Sshd` (`serves.Sshd`) строится над `Api` этой сборки.

Исход смены порта — событие `evt_firewall_ssh_port_change`: `failed` несёт `reason` (`model.PutHow` по причине
исполнителя задания; снято по сроку — `slow`; причина без своего слова — `program`; итог не узнан, а sshd на
прежнем — `interrupted`) и `os` — файл, на котором задание остановилось, и хвост вывода одной строкой.
Такт, следуя за sshd, сначала ставит таблицу (`firewall.ssh_port_put(settled=True)`), затем отметку и событие:
настройка остаётся портом sshd и при отказе постановки (таблицу доведёт сверка `firewall`). Таблица после исхода
смены ставится так же: на новый порт при удаче, на прежний при отказе.
"""
from __future__ import annotations

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall import needs as firewall_needs
from awgbot.agent.kernel.sched import Job, OnStart, Period
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.sshaccess._host import Host
from awgbot.agent.sshaccess.api import Api
from awgbot.agent.sshaccess.change import JOB as CHANGE_JOB
from awgbot.agent.sshaccess.change import Change
from awgbot.agent.sshaccess.drift import Drift
from awgbot.agent.sshaccess.events import ONCE
from awgbot.agent.sshaccess.ops import SshAccess
from awgbot.agent.sshaccess.store import MODULE, Store

NAME = MODULE
DRIFT_JOB = "sshaccess.drift"


def build(base: Base, *, host: Host, firewall: firewall_api.Inbound) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    change = Change(host=host, firewall=firewall, store=store, events=base.events, timer=base.timer,
                    clock=base.clock)
    ops = SshAccess(host=host, firewall=firewall, change=change)
    drift = Drift(ops=ops, host=host, firewall=firewall, store=store, events=base.events)
    return Built[Api](NAME, Api, ops,
                      jobs=(Job(DRIFT_JOB, Period("monitor"), drift.tick, wake=("firewall",)),
                            Job(CHANGE_JOB, OnStart(), change.tick, late="run", acts="host")),
                      once=ONCE)


__all__ = ["CHANGE_JOB", "DRIFT_JOB", "NAME", "build"]
