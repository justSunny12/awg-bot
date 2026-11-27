"""api.py — договор модуля net: сокеты, которых процесс агента сам открыть не может.

Привязка сокета к интерфейсу требует прав; служба хоста открывает сокет по закрытому перечню назначений (`Purpose`) и
отдаёт его дескриптором. Пространство, вид сокета и его параметры называет
назначение; от вызывающего — только то, что назначение у него спрашивает, и
только по форме. Открыта операция классу `agent`; терминалу — нет. Слушатель канала конфигурации на адресе
линка слота открывает процесс агента сам: порт выше `PORT_FLOOR`, пространство хоста.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.net.model import Purpose
from awgbot.proto.ops import read
from awgbot.proto.types import Addr4, Fd, IfName, Port


class Api(Protocol):
    @read
    def socket(self, purpose: Purpose, addr: Addr4 | None = None, port: Port | None = None,
               iface: IfName | None = None) -> Fd:
        """Открытый сокет назначения `purpose` — дескриптором; дальше он целиком у
        вызывающего (режим блокировки ставит он сам).

        Что назначение спрашивает (иное названное или неназванное нужное — `invalid`
        с местом и `why: extra | missing`):
        - `uplink_dns` — `iface`: UDP через интерфейс AWG аплинка, без своего адреса.

        Порт ниже `PORT_FLOOR` — `invalid{why: privileged}`. Интерфейс — только
        интерфейс AWG, поднятый в ядре: иначе `failed{why: no_iface}`. Отказы
        исполнения — `failed{why}`: `device` (привязка к интерфейсу), `bind` (адрес и
        порт); ошибка ОС — словом errno в `detail`."""
