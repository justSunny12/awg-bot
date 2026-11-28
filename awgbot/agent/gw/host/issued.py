"""issued.py — метка выпуска применённого и токен пометки «я шлюз с таким аплинком».

Метку выпуска применённого хранят база агента и обвязка (её пишет и скрипт обвязки, когда конфигурацию
запускают руками); действует старшая из двух. Двигается она и сменой ключей линка: прежние конфигурации несут
прежние ключи, и скрипт обвязки при ручном запуске отвергнет выпущенное раньше метки.

Токен пометки — для канала, если шлюз у сервера не помечен; побочных эффектов нет: пометку решил скрипт обвязки
при последнем прогоне, ключ аплинка — с машины. Ручная пересылка остаётся как была: канал лишь избавляет
человека от копирования сообщения между чатами.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Final

from awgbot.agent.gw.host._host import Ifaces, Rig
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import sign
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.gateway")

UNMARKED: Final = ("unmarked", "foreign", "unconfirmed")    # пометка, при которой канал несёт токен


class Issued:
    def __init__(self, *, rig: Rig, ifaces: Ifaces, store: Store, clock: Clock, prober: Prober,
                 hostname: Callable[[], str]) -> None:
        self._rig: Final = rig
        self._ifaces: Final = ifaces
        self._store: Final = store
        self._clock: Final = clock
        self._prober: Final = prober
        self._hostname: Final = hostname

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

    def claim(self) -> str | None:
        """Токен пометки, если шлюз у сервера не помечен; иначе (и «не узнать») — `None`."""
        st = reads.state(self._rig)
        mark = st.mark if st is not None and st.applied else "unknown"
        if mark not in UNMARKED:
            return None
        iface = self._prober.uplink_if()
        if not iface:
            return None
        try:
            pub = str(self._ifaces.params(iface).pub)
            conf = self._rig.gw_link_get("link")
        except HostRefused as e:
            log.warning("gateway: claim для канала не собран: %s", e)
            return None
        priv = next((ln.value for ln in (conf.lines if conf is not None else ())
                     if ln.section == "Interface" and ln.key.lower() == "privatekey"), "")
        if not pub or not priv:
            return None
        try:
            return sign.sign(priv, pub, self._hostname(), now=self._clock.now().timestamp())
        except ValueError as e:
            log.warning("gateway: claim для канала не собран: %s", e)
            return None


__all__ = ["Issued", "UNMARKED"]
