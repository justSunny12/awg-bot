"""serves.py — исполнения портов, которые модуль gw.mon ставит нижним. Строятся только над `Api`, который отдала
`gw/mon/build.py` (над чужим объектом — `AssemblyError`).

- `Egress` — порт `notify.mail.Egress`: письмо шлюза пробуется, только когда выход наружу есть — живая проба к
  целям `app.gateway.egress_targets` (`EGRESS_PROBE_S` на цель), без улик: письмо уходит сейчас, вердикт прошлого
  замера мог устареть;
- `Presence` — порт `notify.eventq.Presence`: положение интерфейса шлюза для очереди событий (три положения —
  `presence.py`). Очередь спрашивает при каждом выпуске; чтение не ответило — «свой канал не доказан» и «интерфейс
  есть»: события ждут в очереди, а не пропадают строкой журнала.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.mon import presence
from awgbot.agent.gw.mon.api import Api
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.mon.ops import Mon
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.mon")


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, Mon):
        raise AssemblyError("исполнение порта gw.mon — только над модулем gw.mon этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Egress:
    def __init__(self, mon: Api) -> None:
        self._ctx: Final = _ctx(mon)

    def ready(self) -> bool:
        return self._ctx.egress.probe() is not None


class Presence:
    def __init__(self, mon: Api) -> None:
        self._ctx: Final = _ctx(mon)

    def own(self) -> bool:
        near = self._ctx.near
        try:
            return presence.own(near.telegram, near.identity)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: диалог администратора с ботом шлюза не проверен: %s", e)
            return False

    def absent(self) -> bool:
        try:
            return presence.absent(self._ctx.near.telegram)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: адаптер Telegram не прочитан: %s", e)
            return False


__all__ = ["Egress", "Presence"]
