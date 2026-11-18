"""model.py — типы договора gw.svc: сервисы соседних сетей (SMB в туннеле).

Свою сеть шлюз обозревает mDNS и называет серверу записями (`wire.gwchan.services.Service`); записи соседних сетей
от сервера — недоверенные: чистка по подсетям соседей из юнита обвязки, затем служба хоста кладёт их в резолвер
шлюза типом (`lan.services_put(services, nets)`), шаблона файла резолвера в агенте нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final

from awgbot.agent.gw.channel.model import Broken
from awgbot.proto.types import Max, SysText

Name = Annotated[str, Max(63)]


@dataclass(frozen=True)
class Smb:
    """SMB в туннеле: работает ли функция (у шлюза названы локальные подсети — строка юнита `LAN_SUBNETS`), свои серверы и серверы соседних сетей (имена), присылал ли
    сервер записи хоть раз, поломка применения записей (код и текст системы)."""
    active: bool
    own: tuple[Name, ...]
    peer: tuple[Name, ...]
    ever: bool
    broken: Broken
    detail: SysText


SCAN_EVERY_S: Final = 15 * 60                    # обзор своей сети; сдвиг 40 %, первый — через 2–5 мин
GONE_AFTER: Final = 3                            # исчезновение — после стольких обзоров подряд
SETTINGS: Final = ()

__all__ = ["GONE_AFTER", "Name", "SCAN_EVERY_S", "SETTINGS", "Smb"]
