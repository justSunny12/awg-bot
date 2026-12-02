"""issued.py — метка выпуска применённого.

Метку выпуска применённого хранят база агента и обвязка (её пишет и скрипт обвязки, когда конфигурацию
запускают руками); действует старшая из двух. Двигается она и сменой ключей линка: прежние конфигурации несут
прежние ключи, и скрипт обвязки при ручном запуске отвергнет выпущенное раньше метки.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Final

from awgbot.agent.gw.host._host import Rig
from awgbot.agent.gw.host.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.gateway")


class Issued:
    def __init__(self, *, rig: Rig, store: Store, clock: Clock) -> None:
        self._rig: Final = rig
        self._store: Final = store
        self._clock: Final = clock

    def _at(self, raw: object) -> datetime | None:
        try:
            return self._clock.parse(str(raw)) if raw else None
        except ValueError:
            return None

    def issued(self) -> Moment | None:
        """Старшая из своего ключа и метки хоста. Хост не ответил — своя (её одну и знаем)."""
        own = self._at(self._store.issued_at())
        try:
            on_host = self._at(self._rig.gw_issued())
        except HostRefused:
            on_host = None
        best = max((m for m in (own, on_host) if m is not None), default=None)
        return None if best is None else self._clock.moment(best)

    def raise_(self, at: Moment) -> None:
        """Применённое — не старее `at`. Хост не записал — строка журнала: своя метка уже стоит."""
        want = self._at(at)
        if want is None:
            return
        now = self._at(self.issued())
        if now is not None and want <= now:
            return
        moment = self._clock.moment(want)
        self._store.issued_at_put(moment)
        try:
            self._rig.gw_issued_put(moment)
        except HostRefused as e:
            log.warning("gateway: метка выпуска не записана в обвязку: %s", e)


__all__ = ["Issued"]
