"""
srvaddr.py — адрес сервера AWG, по которому до него дошли на деле: общие правила сторон.

Сервер сменил публичный адрес — линк слота его шлюзов смотрит на прежний, а канал
конфигурации идёт внутри линка: документом новый адрес шлюзу не доставить.
Адрес — подсказка, доказательство —
рукопожатие на ключах: шлюз пробует адрес в ядре и оставляет его, только если рукопожатие
линка стало новее начала пробы.

Здесь — то, что стороны обязаны считать одинаково: какой адрес годится (одноадресный IPv4),
как разобрать «хост:порт», когда рукопожатие свежее и сколько длится проба.
"""
from __future__ import annotations

import ipaddress
from typing import Final

FRESH_S: Final = 180              # рукопожатие свежее — тот же порог, что у аплинка шлюза
PROBE_S: Final = 90               # сколько ждать рукопожатия на подсказанном адресе


def unicast(ip: object) -> str:
    """Адрес строкой, если это одноадресный IPv4, куда можно стучаться; иначе пусто. Не годятся:
    не адрес, IPv6, `0.0.0.0`, петля, многоадресный, широковещательный и зарезервированный
    блок. Частные сети годятся: стенд и сервер за NAT площадки живут в них."""
    if not isinstance(ip, str):
        return ""
    try:
        a = ipaddress.IPv4Address(ip.strip())
    except ValueError:
        return ""
    if a.is_unspecified or a.is_loopback or a.is_multicast or a.is_reserved:
        return ""
    return str(a)


def split(endpoint: object) -> tuple[str, int]:
    """(хост, порт) из «хост:порт»; не разобрать — ("", 0). Хост — как записан (имя или адрес)."""
    host, sep, port = str(endpoint or "").strip().rpartition(":")
    if not sep or not port.isdigit() or not 0 < int(port) < 65536:
        return "", 0
    return host.strip("[]"), int(port)


def fresh_host(endpoint: object, handshake: int | None, now: float) -> str:
    """Адрес пира, если ядро видит его по свежему рукопожатию и это одноадресный IPv4; иначе
    пусто — «сейчас не вижу», а не «адреса нет»."""
    if handshake is None or not 0 <= now - int(handshake) <= FRESH_S:
        return ""
    return unicast(split(endpoint)[0])

