"""build.py — сборка модуля sshaccess (сервер; на шлюзе договор исполняет сторона `gw.sshaccess`).

    firewall_sshd: Bind[firewall_needs.Sshd] = Bind("firewall.sshd")
    firewall = firewall_build.build(base, …, sshd=firewall_sshd, …)
    sshaccess = sshaccess_build.build(base, host=sshaccess_core.Core(host), firewall=firewall.api)
    firewall_sshd.put(sshaccess_serves.Sshd(sshaccess.api))        # порт `firewall.Sshd`

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `host.sshd_listening`,
  `sshd_owner`, `port_busy`, `sshd_port_put` с ожиданием задания до `PORT_PUT_S` и
  `port_put_result`; у `Core` есть `monotonic` — часы срока ожидания задания; тестам — по
  протоколу `_host.Host`);
- `firewall` — половина договора `firewall.Inbound`: порт таблицы (`filter().ssh_port`), включён ли
  фильтр (`enabled`), смена порта таблицы (`ssh_port_put`).

Модуль объявляет ядру: такт `sshaccess.drift` (период `monitor`, будится коммитом и правкой настроек
`firewall`), логическое имя «уже сказано» `sshaccess.drift_told`. Шагов старта и замечаний нет.
Ключ состояния — `st_sshaccess` (`ssh_port_drift_seen`). Исполнение порта `firewall.Sshd`
(`serves.Sshd`) строится над `Api` этой сборки.

Отказ `failed{why: sshd}` при смене порта несёт `how` (`model.PutHow` по причине исполнителя
задания; снято по сроку — `slow`; причина без своего слова — `program`), `path` — файл, на котором
задание остановилось (`None` — не назван или данные итога не прочитаны), `detail` — хвост вывода.
Такт, следуя за sshd, сначала ставит таблицу (`firewall.ssh_port_put`), затем отметку и событие: таблица
не встала, а порт таблицы прежний — ни отметки, ни события, повтор следующим тактом; порт таблицы уже за sshd
(настройка остаётся портом sshd, таблицу доведёт сверка `firewall`) — отметка и событие, как при успехе.
Смена порта при отказе sshd возвращает порт таблицы тем же вызовом `firewall.ssh_port_put`: настройка
возвращается всегда, отказ постановки таблицы — строка журнала.
"""
from __future__ import annotations

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall import needs as firewall_needs
from awgbot.agent.kernel.sched import Job, Period
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.sshaccess._host import Host
from awgbot.agent.sshaccess.api import Api
from awgbot.agent.sshaccess.drift import Drift
from awgbot.agent.sshaccess.events import ONCE
from awgbot.agent.sshaccess.ops import SshAccess
from awgbot.agent.sshaccess.store import MODULE, Store

NAME = MODULE
DRIFT_JOB = "sshaccess.drift"


def build(base: Base, *, host: Host, firewall: firewall_api.Inbound) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    ops = SshAccess(host=host, firewall=firewall)
    drift = Drift(ops=ops, host=host, firewall=firewall, store=store, events=base.events)
    return Built[Api](NAME, Api, ops,
                      jobs=(Job(DRIFT_JOB, Period("monitor"), drift.tick, wake=("firewall",)),),
                      once=ONCE)


__all__ = ["DRIFT_JOB", "NAME", "build"]
