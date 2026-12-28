"""ops.py — исполнение договора модуля health: факты о хосте как о машине.

Ресурсы экрану — из записи последнего замера, без обращения к хосту; замер сейчас и серии — у
`measure.Meter`. Загрузка читается у службы хоста один раз на процесс: за жизнь процесса она не
меняется. Отказ службы хоста при чтении фактом не становится: операция отказывает (`boot`,
`measure`) либо поле — `None`.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Callable, Final

from awgbot.agent.health import calc
from awgbot.agent.health._host import Host
from awgbot.agent.health.measure import Meter
from awgbot.agent.health.model import (ALERT_STREAK, ALERTS_ON, KERNEL_NAMES, AwgModule, Boot, Hardware, Resources, Smart,
                                       Taken, fresh_age)
from awgbot.agent.health.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.host import HostRefused

log = logging.getLogger("awgbot.agent.health")

# карты памяти SMART не отдают: вопрос службе хоста о них — лишний запуск программы
_NO_SMART: Final = "/dev/mmcblk"
_SMART: Final[dict[str, Smart]] = {"OK": "ok", "FAIL": "fail"}


class Health:
    def __init__(self, *, store: Store, host: Host, conf: Conf, meter: Meter, clock: Clock,
                 period: Callable[[], int]) -> None:
        self._store: Final = store
        self._host: Final = host
        self._conf: Final = conf
        self._meter: Final = meter
        self._clock: Final = clock
        self._period: Final = period
        self._lock: Final = threading.Lock()
        self._boot: Boot | None = None

    def boot(self) -> Boot:
        with self._lock:
            if self._boot is not None:
                return self._boot
        got = self._host.boot()
        found = Boot(id=got.id, at=got.at)
        with self._lock:
            self._boot = found
        return found

    def resources(self) -> Resources | None:
        with self._store.snapshot():
            raw = self._store.metrics()
        got = calc.decode(raw)
        if got is None:
            return None
        try:
            age: float | None = (self._clock.now() - self._clock.parse(got.at)).total_seconds()
        except ValueError:
            age = None
        return replace(got, fresh=fresh_age(age, int(self._period())))

    def remarks_mute(self, mark: str) -> bool:
        with self._store.tx():
            told = self._store.remarks_told()
            if not told or calc.mark(told) != mark:
                return False
            self._store.remarks_muted_put(self._store.remarks_muted() | told)
        return True

    def measure(self) -> Resources:
        return self._meter.measure()

    def awg_module(self) -> AwgModule:
        got = self._host.awg_module()
        return AwgModule(version=got.version, srcversion=got.srcversion)

    def taken(self) -> Taken:
        return self._meter.taken()

    def observed(self, taken: Taken) -> None:
        self._meter.observed(taken)

    def hardware(self, static: bool = True, taken: Taken | None = None) -> Hardware:
        temp: int | None = None
        board = False
        dev: str | None = None
        if taken is not None:
            temp, board, dev = taken.temp_mc, taken.board, taken.root_dev
        else:
            try:
                m = self._host.metrics()
                temp, board, dev = m.soc_temp_mc, bool(m.board), m.root_dev
            except HostRefused as e:
                log.info("железо: замер не прочитан: %s", e)
        throttled: int | None = None
        # слово питания — только у одноплатника: вне платы спрашивать — запуск программы и строка журнала каждым
        # тактом ради ответа «слова нет»; замер не прочитан — плата неизвестна, слово тоже не спрашиваем
        if board:
            try:
                throttled = self._host.throttled()
            except HostRefused as e:
                log.info("железо: слово питания не прочитано: %s", e)
        smart: Smart | None = None
        if not static:
            return Hardware(temp_mc=temp, throttled=throttled, smart=None, kernels_total=None, kernels_missing=None,
                            missing_names=())
        if dev and not dev.startswith(_NO_SMART):
            try:
                verdict = self._host.smart(dev)
                smart = _SMART.get(verdict) if verdict is not None else None
            except HostRefused as e:
                log.info("железо: SMART %s не прочитан: %s", dev, e)
        total: int | None = None
        missing: int | None = None
        names: tuple[str, ...] = ()
        try:
            k = self._host.kernels()
            total, missing, names = int(k.total), int(k.missing), tuple(k.missing_names)[:KERNEL_NAMES]
        except HostRefused as e:
            log.info("железо: ядра не прочитаны: %s", e)
        return Hardware(temp_mc=temp, throttled=throttled, smart=smart, kernels_total=total, kernels_missing=missing,
                        missing_names=names)

    def alert_streak(self) -> int:
        return int(self._conf.get(ALERT_STREAK))

    def alerts_on(self) -> bool:
        return bool(self._conf.get(ALERTS_ON))


__all__ = ["Health"]
