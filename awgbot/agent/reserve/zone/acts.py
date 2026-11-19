"""acts.py — исполнитель действий автоматов над зоной (`Host(op=ZoneAct)`), идемпотентный по ключу.

Действие исполняется не меньше одного раза: движок, застигнутый перезапуском между исходом и его записью, зовёт
исполнителя снова под тем же ключом. Исход каждого исполненного действия ложится в запись `rsv_guest_links` до
ответа движку — повтор под тем же ключом отдаёт его, не зовя службу хоста. Окно между ответом службы хоста и записью
исхода (перезапуск ровно в нём) повторяет вызов: скрипты зоны сходятся к одному состоянию («поднять», «снять»,
«положить файл»), второй вызов того же не ломает. `ZoneLinksDrop` снимает запись целиком — исход не запоминается:
его повтор не находит сторон и службу хоста не зовёт.
"""
from __future__ import annotations

import json
import logging
from typing import Callable, Final, Protocol

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.zone.api import ZoneHost
from awgbot.agent.reserve.zone.model import (EV_FAILED, EV_OK, ZoneAct, ZoneDone, ZoneFailed, ZoneGuestPut,
                                             ZoneGuestStart, ZoneGuestStop, ZoneLinksDrop, ZoneOp, ZoneRefused,
                                             ZoneRelay, ZoneRelayFlush, ZoneServe, ZoneShell, ZoneStore,
                                             ZoneTeardown, ZoneTools, ZoneWipe)
from awgbot.agent.reserve.zone.needs import Released, Telegram
from awgbot.agent.reserve.zone.record import Outcome, Store
from awgbot.common.nets import noverlap
from awgbot.core.zone.model import Tool, ZoneNets
from awgbot.proto.types import Port, sys_text

log = logging.getLogger("awgbot.agent.reserve")

_OP: Final[dict[type, ZoneOp]] = {
    ZoneShell: "shell", ZoneStore: "store", ZoneServe: "serve", ZoneRelay: "relay", ZoneRelayFlush: "relay_flush",
    ZoneTeardown: "teardown", ZoneWipe: "wipe", ZoneGuestStart: "guest_start", ZoneGuestStop: "guest_stop",
    ZoneGuestPut: "guest_put", ZoneTools: "tools", ZoneLinksDrop: "links_drop"}
_WARN_MAX: Final = 16
_CODE_MAX: Final = 64


class NoReplica(Exception):
    """`ZoneGuestPut(rep.bin)`, а снимка, принятого словом `released`, у приёма нет."""


class Zone(Protocol):
    """Что исполнитель берёт у зоны (тот же объект, что исполняет `api.Zone`)."""

    def nets(self) -> ZoneNets: ...

    def fit(self, db_bytes: int = 0) -> int: ...

    def tools_missing(self) -> tuple[Tool, ...]: ...


def tg_pool(telegram: Telegram) -> bytes:
    """Пул адресов Telegram гостю (`tg_pool.json`): сети ядра и выученные, без пересечений."""
    nets = telegram.networks()
    return json.dumps({"pool": noverlap([str(n) for n in (*nets.core, *nets.learned)])}).encode("utf-8")


def _short(v: str) -> str:
    return str(v)[:_CODE_MAX]


class Acts:
    def __init__(self, zone: Zone, host: ZoneHost, store: Store, telegram: Telegram, *, released: Released,
                 channel_port: Callable[[], int], links_drop: Callable[[], None]) -> None:
        self._zone: Final = zone
        self._host: Final = host
        self._store: Final = store
        self._telegram: Final = telegram
        self._released: Final = released
        self._channel_port: Final = channel_port
        self._links_drop: Final = links_drop

    def execute(self, op: ZoneAct, key: str) -> Event:
        name = _OP[type(op)]
        if isinstance(op, ZoneLinksDrop):
            self._links_drop()
            return Event(EV_OK, ZoneDone(name))
        with self._store.lock:
            seen = self._store.get().outcome(key)
        if seen is not None:
            return self._event(seen)
        outcome = self._run(name, op)
        with self._store.lock:
            self._store.put(self._store.get().with_done(key, outcome))
        return self._event(outcome)

    @staticmethod
    def _event(outcome: Outcome) -> Event:
        return Event(EV_OK if isinstance(outcome, ZoneDone) else EV_FAILED, outcome)

    def _run(self, name: ZoneOp, op: ZoneAct) -> Outcome:
        try:
            warns = self._call(op)
        except ZoneRefused as e:
            log.warning("резерв: зона %s: %s %s", name, e.end, e.why)
            return ZoneFailed(name, e.end, why=_short(e.why), detail=sys_text(e.detail))
        except HostRefused as e:
            r = e.refusal
            log.warning("резерв: зона %s: служба хоста отказала: %s", name, e)
            return ZoneFailed(name, "host", code=_short(r.code), why=_short(r.why), detail=sys_text(r.detail))
        except NoReplica:
            log.warning("резерв: снимка для гостя нет — %s не исполнено", name)
            return ZoneFailed(name, "refused", why="no_replica")
        return ZoneDone(name, tuple(_short(w) for w in warns[:_WARN_MAX]))

    def _call(self, op: ZoneAct) -> tuple[str, ...]:
        nets = self._zone.nets()
        host = self._host
        if isinstance(op, ZoneShell):
            return host.shell(nets, Port(int(self._channel_port())))
        if isinstance(op, ZoneStore):
            return host.store_mount(nets, int(op.size_mb))
        if isinstance(op, ZoneServe):
            return host.serve(nets, op.webhook_port)
        if isinstance(op, ZoneRelay):
            return host.relay(nets, op.to)
        if isinstance(op, ZoneRelayFlush):
            return host.relay_flush(nets)
        if isinstance(op, ZoneTeardown):
            return host.teardown(nets)
        if isinstance(op, ZoneWipe):
            return host.wipe(nets)
        if isinstance(op, ZoneGuestStart):
            # потолок по базе, с которой гость стартует сейчас; сбой — строка журнала, старт идёт
            self._zone.fit(int(op.db_bytes))
            host.guest_start()
            return ()
        if isinstance(op, ZoneGuestStop):
            host.guest_stop()
            return ()
        if isinstance(op, ZoneGuestPut):
            host.guest_put(op.name, self._content(op))
            return ()
        if isinstance(op, ZoneTools):
            missing = set(self._zone.tools_missing())
            names = tuple(n for n in op.names if n in missing)
            return host.install_tools(names) if names else ()
        raise TypeError(type(op).__name__)

    def _content(self, op: ZoneGuestPut) -> bytes:
        if op.name == "rep.bin":
            blob = self._released()
            if not blob:
                raise NoReplica()
            return blob
        if op.name == "tg_pool.json":
            return tg_pool(self._telegram)
        return b"1"                                          # tg_take: отметка «ставить вебхук» — факт записи


__all__ = ["Acts", "NoReplica", "tg_pool"]
