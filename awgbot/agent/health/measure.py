"""measure.py — замер ресурсов хоста, серии тревог и их события.

Такт мерит загрузку процессора разницей тиков с прошлым тактом (среднее за период, без пауз).
Первый такт процесса базы не имеет: он берёт два чтения с окном `WINDOW_S`, и такой замер снят во
время старта самого процесса (импорты, база, сверки) — заведомо выше обычного. Его показывают, но
серий он не двигает (прогрев): при частых перезапусках из одних таких замеров складывались бы
тревога и её отбой. Замер, запись, серии и события — одной транзакцией.

Чтение хоста (`taken`) и запись (`observed`) — порознь: у сервера их зовёт подряд свой такт (`tick`), на шлюзе — такт
монитора, который берёт из того же чтения температуру платы и пишет замер одной транзакцией с фактами обхода.

Тревога ресурса считается сказанной по доставке (действие «после доставки» `health.resource_armed` /
`_disarmed`): запрос выпуска повторяется каждым замером, пока его не назовут доставленным. Слово, которое ждало и перестало быть
правдой (тревога не доставлена, а замеры уже в норме; отбой не доставлен, а беда вернулась), снимается с нити
ресурса на краю серии: взведение по доставке не трогается.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.health import calc
from awgbot.agent.health._host import Host
from awgbot.agent.health.model import (ALERT_STREAK, ALERTS_ON, THRESHOLD_CPU, THRESHOLD_DISK, THRESHOLD_RAM, Load,
                                       Resource, Resources, Streak, Taken)
from awgbot.agent.health.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Role
from awgbot.core.host.model import CpuTicks, Metrics
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.health")

RESOURCES: Final[tuple[Resource, ...]] = ("cpu", "ram", "disk")
WINDOW_S: Final = 0.25                       # окно замера процессора без базы прошлого такта
_THRESHOLDS: Final = {"cpu": THRESHOLD_CPU, "ram": THRESHOLD_RAM, "disk": THRESHOLD_DISK}


class Meter:
    def __init__(self, *, store: Store, host: Host, conf: Conf, clock: Clock, events: Emitter, role: Role,
                 sleep: Callable[[float], None], hostname: Callable[[], str]) -> None:
        self._store: Final = store
        self._host: Final = host
        self._conf: Final = conf
        self._clock: Final = clock
        self._events: Final = events
        self._role: Final = role
        self._sleep: Final = sleep
        self._hostname: Final = hostname
        self._lock: Final = threading.Lock()
        self._base: CpuTicks | None = None       # тики прошлого такта (память процесса)

    # ── замер ────────────────────────────────────────────────────────────────

    def _name(self) -> str | None:
        """Имя машины для замера. Спрашивается каждым замером: имя меняют без перезапуска агента. Не узнать —
        `None`, а не повод терять сам замер."""
        try:
            name = self._hostname()
        except OSError:
            return None
        return name[:64] or None

    def _window(self) -> tuple[Metrics, Load | None]:
        """Два чтения с окном: загрузка процессора за окно и замер второго чтения."""
        first = self._host.metrics()
        self._sleep(WINDOW_S)
        second = self._host.metrics()
        cpu = calc.cpu(first.cpu, second.cpu) if first.cpu is not None and second.cpu is not None else None
        return second, cpu

    def measure(self) -> Resources:
        """Замер по кнопке: загрузка процессора — разницей с базой прошлого такта (одно чтение; окно в четверть
        секунды мерило бы обработку самого запроса), без базы — два чтения с окном; запись; серий не двигает и
        базы такта не трогает."""
        with self._lock:
            base = self._base
        if base is None:
            m, cpu = self._window()
        else:
            m = self._host.metrics()
            cpu = calc.cpu(base, m.cpu) if m.cpu is not None else None
        got = calc.resources(m, cpu, self._clock.moment(), self._name())
        with self._store.tx():
            self._store.metrics_put(calc.encode(got))
        return got

    def taken(self) -> Taken:
        """Чтение хоста тактом: база загрузки процессора — от него; ничего не пишет. Служба хоста не ответила —
        `HostRefused`, база прежняя."""
        with self._lock:
            base = self._base
        if base is None:
            m, cpu = self._window()
            warm = cpu is not None               # замера нет — нечего и прогревать
        else:
            m = self._host.metrics()
            cpu = calc.cpu(base, m.cpu) if m.cpu is not None else None
            warm = False
        if m.cpu is not None:
            with self._lock:
                self._base = m.cpu
        return Taken(resources=calc.resources(m, cpu, self._clock.moment(), self._name()), warm=warm,
                     temp_mc=m.soc_temp_mc, board=bool(m.board), root_dev=m.root_dev)

    def observed(self, taken: Taken) -> None:
        """Записать замер такта и двинуть серии — в транзакции вызывающего, вне её — своей."""
        on = bool(self._conf.get(ALERTS_ON)) and not taken.warm
        with self._store.tx():
            self._store.metrics_put(calc.encode(taken.resources))
            if on:
                self._series(taken.resources)

    def tick(self) -> Moment | None:
        try:
            taken = self.taken()
        except HostRefused as e:
            # служба хоста не ответила — замера нет: прежний остаётся, серии стоят, такт не сбой
            log.info("ресурсы хоста не сняты: %s", e)
            return None
        self.observed(taken)
        return None

    # ── серии ────────────────────────────────────────────────────────────────

    def _series(self, got: Resources) -> None:
        need = max(1, int(self._conf.get(ALERT_STREAK)))
        for resource in RESOURCES:
            value: Load | None = getattr(got, resource)
            if value is None:
                continue                        # нет данных — серии не трогаем
            threshold = int(self._conf.get(_THRESHOLDS[resource]))
            hi, lo, armed = self._store.streak(resource)
            # с порогом сравнивается сам замер, а не число, которое покажут: 79,6 при пороге 80 — норма
            now, word = Streak(hi=hi, lo=lo).step(value.centi >= threshold * 100, armed, need)
            self._store.streak_put(resource, now.hi, now.lo)
            if word == "stale":
                self._events.withdraw(self._thread(resource))
            elif word is not None:
                self._say(resource, word == "high", value.shown, threshold, need)

    def _thread(self, resource: Resource) -> str:
        kind = ev.evt_health_gateway_load_high if self._role == "gateway" else ev.evt_health_resource_high
        return events_load.thread_key(kind, resource)

    def _say(self, resource: Resource, high: bool, value: int, threshold: int, streak: int) -> None:
        """Событие ресурса: вариант — сам ресурс. У шлюза — свои записи (слова шлюза: без порога)."""
        if self._role == "gateway":
            if high:
                self._events.emit(ev.evt_health_gateway_load_high, resource, {"value": int(value)})
            else:
                self._events.emit(ev.evt_health_gateway_load_recovered, resource)
            return
        if high:
            self._events.emit(ev.evt_health_resource_high, resource,
                              {"value": int(value), "threshold": int(threshold), "streak": int(streak)})
        else:
            self._events.emit(ev.evt_health_resource_recovered, resource,
                              {"value": int(value), "threshold": int(threshold)})


__all__ = ["Meter", "RESOURCES", "WINDOW_S"]
