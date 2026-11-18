"""model.py — типы договора модуля job: задания службы хоста."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.core.model import Ran
from awgbot.proto.types import Max, Min

JOB_ID: Final = 16                       # знаков в номере задания (hex)
WAIT_MAX: Final = 50                     # с — чтение ждёт итога не дольше (класс «применение» — 60)
KEEP_S: Final = 3600                     # с — столько служба хоста помнит итог законченного задания
JobId = Annotated[str, Min(JOB_ID), Max(JOB_ID)]

# Виды заданий — закрытый перечень (имена реестра заданий службы хоста). Второе задание
# того же вида, пока идёт первое, — отказ `busy{why: job, kind}`.
JobKind = Literal[
    "ifdefine",      # iface.define — интерфейс сервера с нуля
    "usersdns",      # dns.users_* — резолвер пользователей
    "routeprov",     # route.provision — развёртывание обвязки маршрутизации
    "sshdport",      # host.sshd_port_put — смена порта sshd
    "lanlists",      # lan.lists_refresh — списки VPN-транзита шлюза
    "landomain",     # lan.domain_edit, lan.domain_sync — свои списки (правка и полный список — один вид)
    "lanfill",       # lan.domain_fill — адреса доменов в набор
    "lansvc",        # lan.services_put — записи сервисов соседних сетей
    "gwjoin",        # link.gw_join_finish — полная обвязка шлюза после сопряжения
    "zone",          # zone.take — подъём клона в гостевой зоне
    "apt",           # zone.install_tools — пакеты зоны
]
# Варианты «как применено» всех видов заданий (у каждого вида — свои из этого перечня,
# их называет докстрока операции, ставящей задание)
JobHow = Literal["done", "same", "created", "exists", "installed", "added", "removed", "unit"]


@dataclass(frozen=True)
class Started:
    """Ответ операции, которая ставит задание: его номер."""
    job: JobId


@dataclass(frozen=True)
class Job:
    """Задание со слов службы хоста. Идёт — `ran` нет; закончилось — его исход.
    Данные исхода, которых нет в `Ran`, отдают чтения владельцев вида
    (`iface.define_result`, `route.provision_result`, `lan.domain_result`,
    `host.port_put_result`)."""
    id: JobId
    kind: JobKind
    ran: Ran[JobHow] | None


__all__ = ["JOB_ID", "WAIT_MAX", "KEEP_S", "JobId", "JobKind", "JobHow", "Started", "Job"]
