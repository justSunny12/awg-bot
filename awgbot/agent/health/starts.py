"""starts.py — шаг старта и замечание при запуске модуля health.

`health.boot_seen` — «хост перезагружался»: по идентификатору загрузки ядра, а не по аптайму (аптайм
подводит, когда процесс перезапускается несколько раз в первые минуты после загрузки). Первая
виденная загрузка — не перезагрузка; идентификатор запоминается в любом случае. Слово — после
проверок старта: шаг идёт после подъёма сокета агента.

`disk_low` — мало места под каталогом данных агента. Служба хоста не ответила — замечания нет: без
факта его не пишут.
"""
from __future__ import annotations

import logging
import socket
from typing import Final

from awgbot.agent.health import calc
from awgbot.agent.health._host import Host
from awgbot.agent.health.model import DISK_LOW_MB, Boot
from awgbot.agent.health.store import Store
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Remark, Role
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.agent.health")

DISK_LOW: Final = "disk_low"
# место строки в перечне замечаний при запуске — по порядку замечаний сервера выпуска 4.2
DISK_LOW_RANK: Final = 110


def boot_seen(boot: Boot, store: Store, events: Emitter, role: Role) -> None:
    """Сверка загрузки со сказанной: сменилась, и прежняя была, — событие; запись — в любом случае.
    Гостевой экземпляр делит загрузку с хостом второго сервера: о ней говорит сам сервер."""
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


__all__ = ["DISK_LOW", "DISK_LOW_RANK", "boot_seen", "disk_low"]
