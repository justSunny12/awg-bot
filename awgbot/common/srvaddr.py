"""
srvaddr.py — адрес сервера AWG, по которому до него дошли на деле: общие правила трёх сторон.

Сервер сменил публичный адрес — линк слота и зонд кворума его шлюзов смотрят на прежний, а
канал конфигурации идёт внутри линка: документом новый адрес шлюзу не доставить. Второй
сервер пары видит новый адрес по линку пары (ядро меняет адрес пира только по пакетам,
прошедшим ключи линка) и называет его шлюзам первого гостевым каналом — словом `addr{ip}`,
только тем, кто назвал в `hello` возможность `CAP`. Адрес — подсказка, доказательство —
рукопожатие на ключах: шлюз пробует адрес в ядре и оставляет его, только если рукопожатие
линка стало новее начала пробы; тот же приём — у зонда второго сервера к первому.

Здесь — то, что стороны обязаны считать одинаково: какой адрес годится (одноадресный IPv4),
когда рукопожатие свежее, сколько длится проба и как часто один и тот же адрес пробуют
снова, и подстановка хоста в строку `Endpoint` конфига (порт — прежний: порты линка и
интерфейса пользователей вместе с адресом не меняются).
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final

CAP: Final = "addr1"              # возможность `hello` гостевого канала: шлюз знает слово `addr`
FRESH_S: Final = 180              # рукопожатие свежее — тот же порог, что у аплинка шлюза
PROBE_S: Final = 90               # сколько ждать рукопожатия на подсказанном адресе
RETRY_S: Final = 600              # тот же адрес после неудачной пробы — не раньше
HOUR_S: Final = 3600
HOUR_MAX: Final = 3               # разных адресов на пробу за час — не больше

_ENDPOINT: Final = re.compile(r"(?m)^(\s*Endpoint\s*=\s*)(\S+)[ \t]*$")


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


def conf_host(conf: str) -> str:
    """Хост строки `Endpoint` конфига (первой); нет строки или не разобрать — пусто."""
    m = _ENDPOINT.search(str(conf or ""))
    return split(m.group(2))[0] if m else ""


def with_host(conf: str, ip: str) -> str:
    """Тот же конфиг с хостом `ip` в строке `Endpoint`, порт прежний. Адрес не годится, строки
    нет или её не разобрать — конфиг как был: подстановка ничего не портит."""
    addr = unicast(ip)
    if not addr:
        return conf

    def put(m: "re.Match[str]") -> str:
        host, port = split(m.group(2))
        return f"{m.group(1)}{addr}:{port}" if host and port else m.group(0)
    return _ENDPOINT.sub(put, str(conf or ""), count=1)
