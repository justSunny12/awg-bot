"""model.py — типы договора модуля health: здоровье хоста.

Живость службы AWG, простой, перезапуск хоста и загрузка ресурсов. Тревога о
ресурсе — по сериям замеров: столько-то превышений подряд — тревога, столько
же замеров нормы подряд — отбой. Замер без данных серий не двигает.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import Max, Min, Moment

Percent = Annotated[int, Min(0), Max(100)]
Centi = Annotated[int, Min(0), Max(10_000)]              # сотые доли процента
Resource = Literal["cpu", "ram", "disk"]


@dataclass(frozen=True)
class Load:
    """Загрузка ресурса. `shown` — целым процентом, как её пишут человеку;
    `centi` — в сотых долях процента, лишнее отброшено: с порогом сравнивается
    она, а не округлённое число (79,6 % при пороге 80 — норма, хотя пишется «80»)."""
    shown: Percent
    centi: Centi


@dataclass(frozen=True)
class Metrics:
    """Замер ресурсов хоста; `None` — данных нет."""
    cpu: Load | None
    ram: Load | None
    disk: Load | None


@dataclass(frozen=True)
class HostStatus:
    """Здоровье хоста из последнего такта: `ok` — служба AWG отвечает; `at` —
    когда это проверяли (`None` — момент проверки не хранится); `started_at` — метка старта службы; `metrics` —
    последний замер ресурсов и когда он снят."""
    ok: bool
    at: Moment | None
    started_at: Moment | None
    metrics: Metrics
    metrics_at: Moment | None


Deci = Annotated[int, Min(0)]                            # десятые доли гигабайта: так замер их и округляет
Megs = Annotated[int, Min(0)]


@dataclass(frozen=True)
class Disk:
    """Носитель из замера: занято и всего."""
    used: Deci
    total: Deci


@dataclass(frozen=True)
class Shown:
    """Здоровье хоста, как его показывает шапка главной: `ok` — живость для показа
    (отметка показа, без неё — монитора; `None` — ещё не мерили); `started_at` —
    метка старта службы; последний замер ресурсов, память в мегабайтах, носители и
    когда замер снят. Замера нет — ресурсы `None`, носителей нет."""
    ok: bool | None
    started_at: Moment | None
    metrics: Metrics
    ram_used_mb: Megs | None
    ram_total_mb: Megs | None
    disks: list[Disk]
    metrics_at: Moment | None


HealthWhat = Literal["service_down", "service_up", "service_stayed_down"]


@dataclass(frozen=True)
class HealthNote:
    """Что сказать администратору о службе: упала, поднялась, не поднимается
    дольше порога (`minutes` — порог из настроек)."""
    what: HealthWhat
    minutes: Annotated[int, Min(0)] = 0


ResourceWhat = Literal["high", "recovered"]


@dataclass(frozen=True)
class ResourceNote:
    """Что сказать о ресурсе: держится выше порога или вернулся в норму."""
    what: ResourceWhat
    resource: Resource
    value: Percent
    threshold: Percent
    streak: int                                          # длина серии из настроек, как записана
