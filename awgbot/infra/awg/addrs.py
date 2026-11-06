"""addrs.py — часть пакета awg (см. __init__): второй адрес интерфейса AWG сервера —
ответчик кворума резерва (блок util/probenet): отдельной строкой `Address` после
основной, без комментария (инвариант записи концепта «кворум» §3.1: читатели
первой строки видят основной адрес), и на живом интерфейсе — `ip addr replace`
(syncconf адресов не ставит). Делает это core; гостевой экземпляр — сам, прежним
путём (`iface_zone.py`). Здесь же — вид конфига без ключей для сверки (`conf_view`)."""
from __future__ import annotations

import re
from typing import Optional

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты
from awgbot.infra import coreclient
from awgbot.proto.errors import RemoteError
from awgbot.util import probenet

from . import iface_zone as zone
from .common import refused

_ADDRESS_LINE = re.compile(r"^[ \t]*Address[ \t]*=[ \t]*(.*)$")


def with_second(conf: str, cidr: str) -> tuple[str, bool]:
    """Текст конфига со строкой `Address = cidr` сразу после первой строки Address
    (уже есть — как был). (текст, добавлено ли)."""
    lines = conf.split("\n")
    first = None
    for i, line in enumerate(lines):
        m = _ADDRESS_LINE.match(line)
        if m is None:
            continue
        if first is None:
            first = i
        if str(m.group(1)).split("#", 1)[0].strip() == cidr:
            return conf, False
    if first is None:
        return conf, False
    lines.insert(first + 1, f"Address = {cidr}")
    return "\n".join(lines), True


def without(conf: str, cidr: str) -> tuple[str, bool]:
    lines = conf.split("\n")
    out = []
    dropped = False
    for line in lines:
        m = _ADDRESS_LINE.match(line)
        if m is not None and str(m.group(1)).split("#", 1)[0].strip() == cidr:
            dropped = True
            continue
        out.append(line)
    return "\n".join(out), dropped


def ensure_second_address(cidr: str, iface: Optional[str] = None) -> bool:
    """Второй адрес на интерфейсе: в конфиге (отдельной строкой) и на живом
    интерфейсе. True — конфиг изменился."""
    if config.GUEST:
        return zone.ensure_second_address(cidr, iface)
    name = pkg.iface_of(iface)
    with pkg.mutation_lock, pkg.writing():            # файл правит core, но для вотчдога это наша запись
        try:
            return bool(coreclient.iface().addr_put(name, cidr))
        except RemoteError as e:
            raise refused(f"второй адрес на {name}", e) from None


def drop_second_address(cidr: str, iface: Optional[str] = None) -> bool:
    if config.GUEST:
        return zone.drop_second_address(cidr, iface)
    name = pkg.iface_of(iface)
    with pkg.mutation_lock, pkg.writing():
        try:
            return bool(coreclient.iface().addr_del(name, cidr))
        except RemoteError as e:
            raise refused(f"снятие второго адреса с {name}", e) from None


def iface_addrs(iface: Optional[str] = None) -> list[str]:
    """Адреса интерфейса по его конфигу: значения строк `Address`."""
    if config.GUEST:
        return zone.conf_view(iface)[0]
    name = pkg.iface_of(iface)
    try:
        return probenet.values(list(coreclient.iface().addrs(name)))
    except RemoteError as e:
        raise refused(f"адреса интерфейса {name}", e) from None


def conf_view(iface: Optional[str] = None) -> tuple[list[str], list[dict]]:
    """Что записано в конфиге интерфейса, без ключей: адреса интерфейса
    (значения строк `Address`) и пиры — открытый ключ и строки `AllowedIPs`
    как записаны (`{"pubkey": …, "allowed": [значение строки, …]}`).
    Для сверки пиров с базой, правила зондов и учёта трафика: сам текст
    конфига (с закрытым ключом) им не нужен."""
    if config.GUEST:
        return zone.conf_view(iface)
    name = pkg.iface_of(iface)
    try:
        api = coreclient.iface()
        lines, peers = api.addrs(name), api.conf_peers(name)
    except RemoteError as e:
        raise refused(f"конфиг интерфейса {name}", e) from None
    return probenet.values(list(lines)), [{"pubkey": p.pub, "allowed": list(p.allowed)} for p in peers]
