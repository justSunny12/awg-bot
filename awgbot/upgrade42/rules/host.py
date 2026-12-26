"""host.py — что шагам хоста нужно знать об установке 4.2.0: они идут, когда её настроек и базы на местах уже нет.

Строки «ИМЯ=значение», имя может повторяться; читает их `install/lib/upgrade42-old.sh:u42_host`, как данные.

    LISTS     файл списков общего dnsmasq
    CHANNEL   порт канала шлюзов
    IFACE     интерфейс пользователей: основной и окна переезда
    LINK      линк слота; на шлюзе — линк до сервера
    SUBNET    подсеть пользователей: основная и окна переезда
    ADDR      адрес устройства: правило блокировки с другим адресом — чужое
    DNS_OFF   1 — общая служба dnsmasq шлюза выключается (`source.dnsmasq`)
    BLOCKED   адрес, закрытый самой 4.2.0: снимать её правило можно, только когда он закрыт и в 5.0.0
"""
from __future__ import annotations

import ipaddress
from typing import Final, Iterator

from ..errors import MoveError
from ..site import Site
from ..source import dnsmasq, interfaces
from ..source.db import Base

LISTS: Final = "/etc/dnsmasq.d/awgbot-routing.conf"       # умолчания 4.2.0
CHANNEL: Final = "8787"
SUBNET: Final = "10.8.1"


def _port(raw: str) -> str:
    if not (raw.isascii() and raw.isdecimal() and 0 < int(raw) < 65536):
        raise MoveError("link_channel_port", "value")
    return raw


def _subnet(prefix: str) -> str:
    try:
        return str(ipaddress.IPv4Network(f"{prefix.rstrip('.')}.0/24"))
    except ValueError:
        raise MoveError("subnet_prefix", "value") from None


def _address(raw: object) -> str:
    """Адрес устройства станет словом команды iptables: не адрес — отказ."""
    try:
        return str(ipaddress.IPv4Address(str(raw).partition("/")[0]))
    except ValueError:
        raise MoveError("devices.address", "value") from None


def server(site: Site, base: Base) -> Iterator[tuple[str, str]]:
    conf = site.conf
    yield "LISTS", interfaces.setting(conf, "app.routing.dnsmasq_conf", LISTS)
    yield "CHANNEL", _port(interfaces.setting(conf, "app.routing.link_channel_port", CHANNEL))
    found = interfaces.server(conf, base, site.tree)
    yield "IFACE", found.name
    if found.window_name:
        yield "IFACE", found.window_name
    yield from (("LINK", s.link_if) for s in found.slots)
    yield "SUBNET", _subnet(interfaces.setting(conf, "app.network.subnet_prefix", SUBNET))
    if site.window.name:
        yield "SUBNET", _subnet(site.window.prefix)
    # Закрыто то, что закрывают обе версии: причина самого устройства (причина одного профиля адреса не закрывает), а
    # устройство слота шлюза новая версия не закрывает вовсе. Лишний адрес — ожидание таблицы, которой не будет
    slots = {g["device_id"] for g in base.rows("gateways", ("device_id",))}
    for d in base.rows("devices", ("id", "address", "block_reason")):
        if d["address"]:
            yield "ADDR", _address(d["address"])
            if d["block_reason"] and d["id"] not in slots:
                yield "BLOCKED", _address(d["address"])


def gateway(site: Site) -> Iterator[tuple[str, str]]:
    found = interfaces.gateway(site.conf, site.tree)
    yield "CHANNEL", _port((found.unit_env or {}).get("LINK_CHANNEL_PORT") or CHANNEL)
    yield "LINK", found.link_name
    if dnsmasq.goes(site.tree):
        yield "DNS_OFF", "1"


def text(site: Site, base: Base) -> str:
    return "".join(f"{name}={value}\n" for name, value in (server(site, base) if site.role == "server" else gateway(site)))
