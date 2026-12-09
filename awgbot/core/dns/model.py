"""model.py — типы договора модуля dns: перехват DNS пользователей, резолвер пользователей и
резолвер администратора на сервере, вопросы своему резолверу и обзор mDNS на шлюзе.

Формы записей сервисов соседних сетей (константы и чистые функции ниже) — договор: их
проверяет и словарь канала конфигурации (`agent/wire/gwchan`), и служба хоста перед
записью файла резолвера. Рендер файла записей и его построчный белый список — здесь же, один на
обе стороны: файл резолвера администратора на сервере (`dns.records_put`) и входной файл помощника
записей соседей на шлюзе (`lan.services_put`); две копии разошлись бы при первой правке одной.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Annotated, Final, Iterable, Literal, Mapping, Sequence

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


_D: Final = BROWSE_DOMAIN.replace(".", r"\.")
# Построчный белый список файла записей — те же шаблоны, что у помощника записей соседей на шлюзе
# (`awg-lan-services.sh` из `routing-gw-setup.sh`, своим grep): последний рубеж против
# server=/address=/conf-file= в конфиге резолвера, который работает от root.
LINE_RES: Final = tuple(re.compile(p) for p in (
    r"^#.*$",
    r"^local=/" + _D + r"/$",
    r"^ptr-record=l?b\._dns-sd\._udp\.([0-9]{1,3}\.){4}in-addr\.arpa," + _D + r"$",
    r"^ptr-record=l?b\._dns-sd\._udp\." + _D + r"," + _D + r"$",
    r"^ptr-record=_services\._dns-sd\._udp\." + _D + r",_smb\._tcp\." + _D + r"$",
    r'^ptr-record=_smb\._tcp\.' + _D + r',"[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'"$',
    r'^srv-host="[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'",[A-Za-z0-9-]{1,63}\.' + _D + r',[0-9]{1,5}$',
    r'^txt-record="[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'",""$',
    r"^host-record=[A-Za-z0-9-]{1,63}\." + _D + r",[0-9]{1,3}(\.[0-9]{1,3}){3}$",
))


def lines_ok(text: str) -> bool:
    """Каждая непустая строка файла записей совпадает с одним из `LINE_RES`."""
    for line in (text or "").splitlines():
        if line and not any(p.fullmatch(line) for p in LINE_RES):
            return False
    return True


def render_records(items: Sequence[Mapping[str, object]], zones: Sequence[str], owner: str, digest: str) -> str:
    """Файл записей. `items` — записи `{"n": имя, "h": метка хоста, "a": адрес, "p": порт}` по
    форме, в нужном порядке; пусто — пустая строка (файл снимается, а не пишется пустым).
    `owner` — первая строка (комментарий), `digest` — отпечаток источника во второй. Метки
    хостов и имена инстансов делаются уникальными: совпавшие у двух записей (`naspi5`,
    `naspi5-2`; «NAS», «NAS 2» — регистр не в счёт, dnsmasq приводит к нижнему) иначе слились
    бы в один сервер с двумя целями SRV."""
    if not items:
        return ""
    d = BROWSE_DOMAIN
    lines = [owner, f"# hash={digest}", f"local=/{d}/"]
    for z in zones:
        lines.append(f"ptr-record=b._dns-sd._udp.{z},{d}")
        lines.append(f"ptr-record=lb._dns-sd._udp.{z},{d}")
    lines.append(f"ptr-record=b._dns-sd._udp.{d},{d}")
    lines.append(f"ptr-record=lb._dns-sd._udp.{d},{d}")
    lines.append(f"ptr-record=_services._dns-sd._udp.{d},_smb._tcp.{d}")
    used: set[str] = set()
    used_names: set[str] = set()
    for r in items:
        base = str(r["h"])
        host, k = base, 1
        while host in used:
            k += 1
            host = f"{base[:60]}-{k}"
        used.add(host)
        name, k = str(r["n"]), 1
        while name.lower() in used_names:
            k += 1
            name = f"{str(r['n'])[:60]} {k}"
        used_names.add(name.lower())
        inst = f'"{name}._smb._tcp.{d}"'
        lines.append(f"ptr-record=_smb._tcp.{d},{inst}")
        lines.append(f"srv-host={inst},{host}.{d},{r['p']}")
        lines.append(f'txt-record={inst},""')
        lines.append(f"host-record={host}.{d},{r['a']}")
    return "\n".join(lines) + "\n"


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
           "shaped", "reverse_zone", "zones_of", "LINE_RES", "lines_ok", "render_records", "UsersDns", "AdminDns", "Upstream", "MdnsFound", "UsersHow",
           "AdminHow", "Net4"]
