"""starts.py — шаг старта и замечание при запуске модуля health.

`health.boot_seen` — «хост перезагружался»: по идентификатору загрузки ядра, а не по аптайму (аптайм
подводит, когда процесс перезапускается несколько раз в первые минуты после загрузки). Первая
виденная загрузка — не перезагрузка; идентификатор запоминается в любом случае. Слово — после
проверок старта: шаг идёт после подъёма сокета агента.

`disk_low` — мало места под каталогом данных агента. Служба хоста не ответила — замечания нет: без
факта его не пишут.

`parts_autostart` — юнит части не включён на автозагрузку: после перезагрузки хоста часть не поднимется, а
узнать об этом можно было бы только перезагрузкой (обе роли). Данные: `units` — имена юнитов без `.service`
через запятую, `states` — их слова systemd в том же порядке. Служба хоста и агент работают всегда (иначе
некому сказать) — о них говорит любое слово, при котором юнит не поднимется при загрузке. Юнит бота включается
и выключается вместе с адаптером: адаптер сервера бывает выключен, поэтому о нём говорит только
работающий и не включённый юнит. systemd не ответил (поля пусты) или служба хоста не ответила — о юните
замечания нет.
"""
from __future__ import annotations

import logging
import socket
from typing import Final, Mapping

from awgbot.agent.health import calc
from awgbot.agent.health._host import Host
from awgbot.agent.health.model import DISK_LOW_MB, Boot
from awgbot.agent.health.store import Store
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Remark, Role, Sifted
from awgbot.core.unit.model import ENABLED, UnitName
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.agent.health")

DISK_LOW: Final = "disk_low"
# место строки в перечне замечаний при запуске — по порядку замечаний сервера выпуска 4.2
DISK_LOW_RANK: Final = 110
PARTS_AUTOSTART: Final = "parts_autostart"
# в 4.2 автозагрузка самого бота шла первой у обеих ролей
PARTS_AUTOSTART_RANK: Final = 2
# юниты частей роли; (имя, работает всегда): служба хоста и агент — да, бот сервера — только при включённом
# адаптере; у шлюза части бота нет
_ALWAYS: Final[tuple[tuple[UnitName, bool], ...]] = (("awg-core.service", True), ("awg-agent.service", True))
PARTS: Final[Mapping[Role, tuple[tuple[UnitName, bool], ...]]] = {"server": _ALWAYS + (("awg-bot.service", False),),
                                                                  "gateway": _ALWAYS}


def boot_seen(boot: Boot, store: Store, events: Emitter, role: Role) -> None:
    """Сверка загрузки со сказанной: сменилась, и прежняя была, — событие; запись — в любом случае."""
    with store.snapshot():
        prev = store.boot()
    if prev == boot.id:
        return
    with store.tx():
        store.boot_put(boot.id)
        if prev and role in ("server", "gateway"):
            if role == "gateway":
                events.emit(ev.evt_health_host_rebooted, "gateway", {"host": socket.gethostname()})
            else:
                events.emit(ev.evt_health_host_rebooted, "server", {"host": socket.gethostname()})


def sift(store: Store, keys: tuple[str, ...], whole: bool) -> Sifted:
    """Отсев замечаний всех модулей (`wiring.Sift`): без заглушённых `health.remarks_mute`. Сказанный набор помнится —
    глушат его; заглушённое, которого больше нет, забывается."""
    with store.tx():
        muted = store.remarks_muted()
        if whole:
            muted &= frozenset(keys)
            store.remarks_muted_put(muted)
        told = frozenset(keys) - muted
        if told:                           # всё заглушено — сказанное помнится прежнее: его кнопки ещё в чате
            store.remarks_told_put(told)
    return Sifted(told, calc.mark(told))


def disk_low(host: Host) -> tuple[Remark, ...]:
    try:
        fs = host.metrics().data
    except HostRefused as e:
        log.warning("замечания при запуске: место под данными не проверено: %s", e)
        return ()
    if fs is None:
        return ()
    free = calc.free_mb(fs)
    if free >= DISK_LOW_MB:
        return ()
    return (Remark(DISK_LOW, DISK_LOW_RANK, {"free_mb": free, "need_mb": DISK_LOW_MB}),)


def parts_autostart(host: Host, role: Role) -> tuple[Remark, ...]:
    off: list[tuple[str, str]] = []
    for unit, always in PARTS[role]:
        try:
            got = host.unit_state(unit)
        except HostRefused as e:
            log.warning("замечания при запуске: автозагрузка %s не прочитана: %s", unit, e)
            continue
        if not got.file_state or got.file_state in ENABLED:
            continue
        if always or got.active == "active":
            off.append((unit.removesuffix(".service"), got.file_state))
    if not off:
        return ()
    return (Remark(PARTS_AUTOSTART, PARTS_AUTOSTART_RANK,
                   {"units": ", ".join(u for u, _ in off), "states": ", ".join(s for _, s in off)}),)


__all__ = ["DISK_LOW", "DISK_LOW_RANK", "PARTS", "PARTS_AUTOSTART", "PARTS_AUTOSTART_RANK", "boot_seen", "disk_low",
           "parts_autostart", "sift"]
