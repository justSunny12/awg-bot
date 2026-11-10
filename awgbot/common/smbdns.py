"""smbdns.py — записи обзора сервисов SMB соседних сетей для dnsmasq (RFC 6763,
DNS-SD): один рендер на все стороны — резолвер администратора на сервере (его
файл пишет core), получатель на шлюзе (агент) и проверки.

Записи — уже проверенные: имя сервиса (`[A-Za-z0-9 _-]{1,63}`), метка хоста
(строчные буквы, цифры, дефис), адрес IPv4, порт. Домен обзора `awg.internal`
зарезервирован ICANN и апстримом не уходит. Домены обзора клиент ищет в
обратных зонах своих подсетей (`b._dns-sd._udp.<зона>`) — зоны даются
подсетями получателя. Метки хостов и имена инстансов делаются уникальными:
совпавшие у двух записей (`naspi5`, `naspi5-2`; «NAS», «NAS 2» — регистр не в
счёт, dnsmasq приводит к нижнему) иначе слились бы в один сервер с двумя
целями SRV.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Iterable, Mapping, Sequence

BROWSE_DOMAIN: Final = "awg.internal"
SERVICE_TYPES: Final = ("_smb._tcp",)      # пока только SMB: шаблоны файла и помощника завязаны на него
MAX_PEER: Final = 64                       # записей у получателя в сумме
NAME_RE: Final = re.compile(r"[A-Za-z0-9 _-]{1,63}")
HOST_RE: Final = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


_D: Final = BROWSE_DOMAIN.replace(".", r"\.")
# Построчный белый список файла записей — те же шаблоны, что в помощнике
# awg-lan-services.sh (routing-gw-setup.sh): последний рубеж на шлюзе против
# server=/address=/conf-file= из канала. Им проверяют текст и агент (до просьбы
# к core), и core (до записи файла), помощник — своим grep; тест сверяет наборы.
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


def reverse_zone(net: str) -> str:
    """Обратная зона подсети получателя, по которой Mac ищет домены обзора
    (RFC 6763 §11): адрес сети с обнулённой частью хоста, четыре октета
    наоборот — 192.168.68.0/24 → 0.68.168.192.in-addr.arpa."""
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


def shaped(name: str, host: str, addr: str, port: int) -> bool:
    """Запись по форме: имя без краевых и двойных пробелов, метка хоста строчная,
    адрес IPv4, порт в диапазоне."""
    if not (isinstance(name, str) and NAME_RE.fullmatch(name) and name == name.strip() and "  " not in name):
        return False
    if not (isinstance(host, str) and HOST_RE.fullmatch(host) and host == host.lower()):
        return False
    try:
        ipaddress.IPv4Address(addr)
    except (ValueError, TypeError):
        return False
    return isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535


def render(items: Sequence[Mapping[str, object]], zones: Sequence[str], owner: str, digest: str) -> str:
    """Файл записей. `items` — записи `{"n": имя, "h": метка хоста, "a": адрес,
    "p": порт}` по форме, в нужном порядке; пусто — пустая строка (файл снимается,
    а не пишется пустым). `owner` — первая строка (комментарий), `digest` —
    отпечаток источника во второй."""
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
