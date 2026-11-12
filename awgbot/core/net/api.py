"""api.py — договор модуля net: сокеты, которых процесс агента сам открыть не может.

Вход в чужое сетевое пространство и привязка сокета к интерфейсу требуют прав;
служба хоста открывает сокет по закрытому перечню назначений (`Purpose`) и
отдаёт его дескриптором. Пространство, вид сокета и его параметры называет
назначение; от вызывающего — только то, что назначение у него спрашивает, и
только по форме. Открыта операция классу `agent`; гостевому экземпляру,
процессу открытия резерва и терминалу — нет.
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
        - `quo_probe` — `addr`: свой адрес зонда; сокет в пространстве зондов, порт — ядра;
        - `quo_responder` — `addr`, `port`, `iface`: адрес и порт ответчика на интерфейсе AWG;
        - `guest_channel` — `port`: слушатель TCP в гостевой зоне на всех её адресах;
        - `uplink_dns` — `iface`: UDP через интерфейс AWG аплинка, без своего адреса.

        Порт ниже `PORT_FLOOR` — `invalid{why: privileged}`. Интерфейс — только
        интерфейс AWG, поднятый в ядре: иначе `failed{why: no_iface}`. Отказы
        исполнения — `failed` со словом: `no_ns` (пространства нет — зона или
        зонды не подняты), `ns` (вход в пространство не удался), `device`
        (привязка к интерфейсу), `bind` (адрес и порт); ошибка ОС — словом errno в
        `os`. Входа в пространства на этом хосте нет вовсе — `unavailable{why: netns}`."""
