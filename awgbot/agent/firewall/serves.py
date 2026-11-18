"""serves.py — исполнения портов, которые модуль firewall ставит нижним, и свой порт «соседа в роли нет».

- `Nat` — порт `routing.Nat`: маскарад подсети пользователей стоит в принятой таблице (`fw.host_accepted`:
  маскарад включён и подсеть среди подсетей туннеля); принятой нет — `False`; служба хоста не ответила —
  `None` («не узнать» — не «маскарада нет»);
- `Filter` — порт `slots.Filter`: `refresh` — сверка таблицы сейчас (`sync`; отказ поднимается — строгость
  решает зовущий), `enabled` — включён ли фильтр;
- `NoSections` — свой порт `Sections` для роли без пары: разделов нет.

Исполнения строятся над `Api`, который отдала `firewall/build.py` (`AssemblyError` иначе).
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Final

from awgbot.agent.firewall._core import Core
from awgbot.agent.firewall.api import Api
from awgbot.agent.firewall.model import Extra
from awgbot.agent.firewall.ops import Firewall
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.proto.types import Net4

log = logging.getLogger("awgbot.agent.firewall")


def _core(api: Api) -> Core:
    if not isinstance(api, Firewall):
        raise AssemblyError("исполнения портов firewall — только над модулем firewall этой сборки")
    return api._core                                     # общее исполнителя и исполнений портов — внутри пакета


class Nat:
    def __init__(self, firewall: Api) -> None:
        self._core: Final = _core(firewall)

    def covers(self, subnet: Net4) -> bool | None:
        try:
            accepted = self._core.host.accepted()
        except HostRefused as e:
            log.warning("файервол: принятая таблица не прочитана: %s", e)
            return None
        if accepted is None or not accepted.nat:
            return False
        try:
            want = ipaddress.ip_network(str(subnet), strict=False)
            return any(ipaddress.ip_network(str(n), strict=False) == want for n in accepted.tunnel_nets4)
        except ValueError:
            return False


class Filter:
    def __init__(self, firewall: Api) -> None:
        self._api: Final = firewall
        _core(firewall)

    def refresh(self) -> None:
        self._api.sync()

    def enabled(self) -> bool | None:
        return self._api.enabled()


class NoSections:
    def extra(self) -> Extra:
        return Extra()


__all__ = ["Filter", "Nat", "NoSections"]
