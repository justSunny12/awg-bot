"""ops.py — исполнитель договора gw.mon: проверки, железо, «обновить сейчас», «🚑 Восстановить».

Панель обязана рисоваться и на полумёртвом шлюзе — именно тогда она нужнее всего: каждая проба отдаёт значение
(«не проверено»), а не отказ.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Final

from awgbot.agent.gw.host.model import Reasserted
from awgbot.agent.gw.mon import collect
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.mon.model import MONITOR_MINUTES, PUSH_JOB, Hardware, Health, Module
from awgbot.agent.health.model import fresh_age
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.mon")


class Mon:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def _fresh(self, at: str) -> bool:
        c = self._ctx
        try:
            age: float | None = (c.clock.now() - c.clock.parse(at)).total_seconds()
        except ValueError:
            age = None
        return fresh_age(age, 60 * int(c.conf.get(MONITOR_MINUTES)))

    def state(self, live: bool = False) -> Health:
        c = self._ctx
        # замер этого процесса — с моментом замера; запись на диске переписывается только при изменении, её момент
        # — момент записи: по нему свежесть считается, только пока процесс ещё не мерил (после перезапуска)
        kept = c.mem.last if c.mem.last is not None else c.store.health()
        if not live and kept is not None and self._fresh(kept.at):
            return collect.fresh(kept, True)
        try:
            return collect.live(c)
        except (HostRefused, ApiError):
            # живьём не вышло — последнее сохранённое, честно помеченное несвежим
            if kept is None:
                raise
            log.warning("шлюз: живой замер не прошёл — отдан последний сохранённый")
            return collect.fresh(kept, self._fresh(kept.at))

    def hardware(self) -> Hardware:
        c = self._ctx
        got = c.mem.hw
        if got is not None:
            return replace(got, fresh=self._fresh(got.at))
        # замера в этом процессе ещё не было: «не узнать», а не свежие пустые поля
        return Hardware(hostname=c.hostname()[:64], temp_mc=None, power=None, smart=None,
                        kernels_total=None, kernels_missing=(), module=Module(version="", srcversion="", tag=""),
                        at=c.clock.moment(), fresh=False)

    def refresh(self) -> Health:
        c = self._ctx
        c.static.drop()                              # «Статус»: и статику живьём
        try:
            c.near.sshaccess.forget_static()         # и владельца конфига sshd с правилами OMV
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: память SSH-доступа не сброшена: %s", e)
        return collect.take(c, alerts=False).health

    def repair(self) -> Reasserted:
        c = self._ctx
        try:
            done = c.near.gwhost.reassert("repair")
        except (HostRefused, ApiError):
            c.timer.wake(PUSH_JOB)                   # снимок с новым состоянием — серверу и при неудаче
            raise
        try:
            c.near.svc.scan()
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: обзор сервисов своей сети после восстановления не прошёл: %s", e)
        c.timer.wake(PUSH_JOB)
        return done


__all__ = ["Mon"]
