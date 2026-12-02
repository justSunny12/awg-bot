"""serves.py — исполнение общего договора сервера `peers.api.Service` на шлюзе.

Служба AWG шлюза — его линк до сервера: `alive` — по `Link.up` последнего такта монитора (и замеров «🔄 Обновить»),
итог, момент замера и «лежит с» — своим ключом состояния (`alive`); `alive_refresh` — живое чтение `iface.show` линка: интерфейс есть — жива,
интерфейса в ядре нет (`failed`) — лежит, служба хоста молчит — замер не пишется, ответ прежний; `restart` —
мягкий перезапуск линка (`iface.restart`) без пересборки обвязки: секунды обрыва VPN-транзита у всех.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host._host import Ifaces
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.probe import Prober
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers.model import Alive

log = logging.getLogger("awgbot.gateway")

SILENT: Final = frozenset({"unavailable", "timeout", "busy"})   # служба хоста молчит — «не узнать», а не «лежит»


class Service:
    def __init__(self, *, ifaces: Ifaces, facts: Facts, prober: Prober, clock: Clock) -> None:
        self._ifaces: Final = ifaces
        self._facts: Final = facts
        self._prober: Final = prober
        self._clock: Final = clock

    def alive(self) -> Alive:
        got = self._facts.alive()
        return Alive(ok=got.ok, at=got.at, down_since=got.down_since)

    def alive_refresh(self) -> Alive:
        try:
            self._ifaces.show(self._prober.link_if())
            ok = True
        except HostRefused as e:
            if e.refusal.code in SILENT:
                log.warning("живость линка: служба хоста не ответила — замер пропущен: %s", e)
                return self.alive()
            ok = False
        self._facts.alive_mark(ok, self._clock.moment())
        return self.alive()

    def restart(self) -> None:
        self._ifaces.restart(self._prober.link_if())


__all__ = ["SILENT", "Service"]
