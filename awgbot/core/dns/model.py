"""model.py — типы договора модуля dns: перехват DNS пользователей, резолвер пользователей и
резолвер администратора на сервере, вопросы своему резолверу и обзор mDNS на шлюзе.

Формы записей сервисов соседних сетей (константы и чистые функции ниже) — договор: их
проверяет и словарь канала конфигурации (`agent/wire/gwchan`), и служба хоста перед
записью файла резолвера. Рендер файла резолвера — закрытое службы хоста.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Annotated, Final, Iterable, Literal

from awgbot.proto.types import Addr4, Max, Min, Net4, Port

SERVICES: Final = 64                     # записей сервисов в файле резолвера администратора
NETS: Final = 64                         # подсетей, по обратным зонам которых ищут домены обзора
DIGEST: Final = 16                       # знаков отпечатка источника записей
QNAME: Final = 253                       # знаков в имени запроса к своему резолверу
ANSWERS: Final = 256                     # строк ответа своего резолвера за один вопрос
ANSWER: Final = 512                      # знаков в строке ответа (TXT — в кавычках, как печатает программа)
USERS_DNS_S: Final = 240                 # с — срок задания `usersdns`
LISTEN: Final = 16                       # адресов, которые слушает резолвер пользователей
UPSTREAMS: Final = 16                    # апстримов своего резолвера в ответе
MDNS_FOUND: Final = 256                  # записей обзора mDNS в ответе
BROWSE_DOMAIN: Final = "awg.internal"    # домен обзора сервисов соседних сетей
SERVICE_TYPES: Final = ("_smb._tcp",)    # пока только SMB: шаблоны файла и помощника завязаны на него
MAX_PEER: Final = 64                     # записей сервисов соседних сетей у получателя в сумме
Qtype = Literal["A", "PTR", "TXT", "SRV"]            # виды записей, которые спрашивают у своего резолвера
Qclass = Literal["IN", "CH"]                         # CH — служебные записи самого резолвера
MdnsService = Literal["_smb._tcp"]                   # что ищут обзором mDNS в локальной сети
Digest = Annotated[str, Max(DIGEST)]


@dataclass(frozen=True)
class SmbService:
    """Сервис SMB соседней сети: имя (как объявлено), метка хоста (строчная), адрес, порт."""
    name: Annotated[str, Max(63)]
    host: Annotated[str, Max(63)]
    addr: Addr4
    port: Port


def shaped(name: str, host: str, addr: str, port: int) -> bool:
    """Запись сервиса по форме: имя без краевых и двойных пробелов (знаки `[A-Za-z0-9 _-]`,
    1–63), метка хоста строчная (знаки метки DNS), адрес IPv4, порт в диапазоне. Чистая
    функция договора."""
    if not (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9 _-]{1,63}", name)
            and name == name.strip() and "  " not in name):
        return False
    if not (isinstance(host, str) and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", host)
            and host == host.lower()):
        return False
    try:
        ipaddress.IPv4Address(addr)
    except (ValueError, TypeError):
        return False
    return isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535


def reverse_zone(net: str) -> str:
    """Обратная зона подсети, по которой клиент ищет домены обзора (RFC 6763 §11): адрес
    сети, четыре октета наоборот — `192.168.68.0/24` → `0.68.168.192.in-addr.arpa`."""
    n = ipaddress.IPv4Network(str(net).strip(), strict=False)
    return ".".join(reversed(str(n.network_address).split("."))) + ".in-addr.arpa"


def zones_of(nets: Iterable[str]) -> list[str]:
    """Обратные зоны подсетей без повторов, в порядке подсетей."""
    out: list[str] = []
    for n in nets:
        z = reverse_zone(n)
        if z not in out:
            out.append(z)
    return out


@dataclass(frozen=True)
class UsersDns:
    """Резолвер пользователей со слов хоста."""
    installed: bool                                # его конфиг на месте
    listen: Annotated[tuple[Addr4, ...], Max(LISTEN)]   # какие адреса он слушает по конфигу
    active: bool | None                            # служба резолвера активна; systemd не ответил — None


@dataclass(frozen=True)
class AdminDns:
    """Резолвер администратора со слов хоста."""
    installed: bool                                # экземпляр стоит
    upstream: Addr4 | None                         # кому экземпляр отдаёт всё, кроме своих записей
    active: bool | None                            # его служба активна; systemd не ответил — None


@dataclass(frozen=True)
class Upstream:
    """Апстрим своего резолвера и его счётчики: запросов отправлено и сколько из них без ответа."""
    addr: Addr4
    port: Port
    sent: Annotated[int, Min(0)]
    failed: Annotated[int, Min(0)]


@dataclass(frozen=True)
class MdnsFound:
    """Сервис, объявленный в локальной сети по mDNS."""
    name: Annotated[str, Max(63)]
    host: Annotated[str, Max(253)]
    addr: Addr4
    port: Port


UsersHow = Literal["installed", "added", "removed", "unit"]
AdminHow = Literal["done"]

__all__ = ["SERVICES", "NETS", "DIGEST", "QNAME", "ANSWERS", "ANSWER", "USERS_DNS_S", "LISTEN", "UPSTREAMS", "MDNS_FOUND",
           "BROWSE_DOMAIN", "SERVICE_TYPES", "MAX_PEER", "Qtype", "Qclass", "MdnsService", "Digest", "SmbService",
           "shaped", "reverse_zone", "zones_of", "UsersDns", "AdminDns", "Upstream", "MdnsFound", "UsersHow",
           "AdminHow", "Net4"]
