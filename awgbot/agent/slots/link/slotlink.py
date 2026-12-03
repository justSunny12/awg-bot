"""slotlink.py — адреса сторон линка слота /30. Сам линк, каким его называют службе хоста (`SlotLink`), собирает
основа модуля (`_keylink.slot_link`): одни правила формы строки слота для всех частей.
"""
from __future__ import annotations

import ipaddress

from awgbot.proto.types import Addr4


def sides(cidr: str) -> tuple[Addr4, Addr4]:
    """Адреса сторон линка: сервер — первый адрес хоста подсети, шлюз — второй. Не подсеть — `ValueError`."""
    hosts = list(ipaddress.IPv4Network(str(cidr), strict=False).hosts())
    if len(hosts) < 2:
        raise ValueError(f"{cidr}: в подсети линка нет двух адресов")
    return Addr4(str(hosts[0])), Addr4(str(hosts[1]))


__all__ = ["sides"]
