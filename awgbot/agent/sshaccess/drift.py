"""drift.py — такт `sshaccess.drift`: sshd слушает не на порту таблицы.

Расхождение почти всегда — ошибка человека (правил конфиг sshd руками при включённом фильтре — и запер
себя молча), поэтому такт предупреждает, а не следует; следует только при найденном владельце конфига:
облачный образ порт не трогает, а программа управления конфигами — может. Фильтр выключен — вход снаружи
никакой порт не запирает, предупреждать не о чем. Раз на значение: отметка `ssh_port_drift_seen`
ставится тем же шагом, что событие. sshd не запущен или порт не узнать — ничего не пишется и отметка
не снимается: «не узнать» — не «расхождения нет». Владельца конфига не узнать — не решается ничего: ни
следования, ни предупреждения, отметки нет (решит следующий такт).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.sshaccess._host import Host
from awgbot.agent.sshaccess.ops import SshAccess, owner_kind
from awgbot.agent.sshaccess.store import Store
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port

log = logging.getLogger("awgbot.agent.sshaccess")


class Drift:
    def __init__(self, *, ops: SshAccess, host: Host, firewall: firewall_api.Inbound, store: Store,
                 events: Emitter) -> None:
        self._ops: Final = ops
        self._host: Final = host
        self._fw: Final = firewall
        self._store: Final = store
        self._events: Final = events

    def tick(self) -> Moment | None:
        fact = self._ops.port()
        if fact.sshd != "listening":
            return None
        if not fact.drift or not self._fw.enabled():
            self._store.drift_clear()
            return None
        listening = int(fact.listening[0])
        with self._store.snapshot():
            seen = self._store.drift_seen()
        if seen == str(listening):
            return None
        try:
            owner = self._host.owner()
        except HostRefused as e:
            # владелец решает, следовать или предупреждать: не узнали — следующим тактом, отметку не ставим
            log.warning("sshd: владелец конфига не прочитан: %s", e)
            return None
        kind = owner_kind(str(owner.kind))
        if kind != "none":
            try:
                self._fw.ssh_port_put(Port(listening))
            except (HostRefused, ApiError) as e:
                log.warning("sshd: таблица за портом %d не встала: %s", listening, e)
                if not self._followed(listening):
                    return None                          # порт таблицы не сменился — повтор следующим тактом
                # порт таблицы уже за sshd (таблицу доведёт сверка firewall): следующий такт расхождения не
                # увидит, и слово, не сказанное сейчас, не сказалось бы вовсе
            with self._store.tx():
                self._store.drift_seen_put(listening)
                self._events.emit(ev.evt_firewall_ssh_port_followed, "server",
                                  {"before": int(fact.table), "after": listening, "owner": kind})
            return None
        with self._store.tx():
            self._store.drift_seen_put(listening)
            self._events.emit(ev.evt_firewall_ssh_port_locked, "", {"listening": listening, "conf": int(fact.table)})
        return None

    def _followed(self, listening: int) -> bool:
        try:
            return int(self._fw.filter().ssh_port) == int(listening)
        except (HostRefused, ApiError) as e:
            log.warning("sshd: порт таблицы не прочитан: %s", e)
            return False


__all__ = ["Drift"]
