"""interfaces.py — интерфейсы AWG установки 4.2.0: файлы awg-quick, настройки и база рядом, без суда о расхождениях.

Файл разбирается, а не исполняется. Секции складываются, как у awg-quick: адресов может быть несколько — строками и
через запятую, секций `[Peer]` — сколько угодно; повтор того, что бывает одним (ключ, порт), и строка не по форме —
отказ. Закрытого ключа в фактах нет: сравнивать нужно открытые, а он здесь — только «есть и какой отпечаток».
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Final, NamedTuple

from ..errors import SourceError
from . import env
from .conf import Conf
from .db import Base
from .files import Tree

# умолчания 4.2.0 для ключей, которых в файле нет
CONF_DIR: Final = "/etc/amnezia/amneziawg"
MAIN_IF: Final = "awg0"
LINK_IF: Final = "awglink"
GW_UNIT: Final = "awg-link-gw.service"
AWG_STATE: Final = "/etc/awg-bot/awg.state"
GW_STATUS: Final = "/etc/awg-gw/gateway.status"
_UNITS: Final = "/etc/systemd/system"
_IF_NAME: Final = re.compile(r"[A-Za-z0-9_.-]{1,15}")
_DIR: Final = re.compile(r"(?:/[^/\x00]+)+")
_UNIT_NAME: Final = re.compile(r"[A-Za-z0-9_@:-][A-Za-z0-9_.@:-]*\.service")


class Peer(NamedTuple):
    public: str
    allowed: tuple[str, ...]
    endpoint: str


class Iface(NamedTuple):
    """Файл интерфейса. `key_print` — отпечаток закрытого ключа: у двух интерфейсов он совпадать не должен."""
    path: str
    addresses: tuple[str, ...]
    port: int | None
    key_print: str
    peers: tuple[Peer, ...]


@dataclass(frozen=True, slots=True)
class Slot:
    id: int
    link_if: str
    conf: Iface | None


@dataclass(frozen=True, slots=True)
class Server:
    """Интерфейсы сервера. `conf` интерфейса — `None`, когда файла нет; поля окна пусты, когда ключ не задан; `strays` —
    устройства базы, чьего пира нет в файле их интерфейса."""
    name: str
    main: Iface | None
    window_name: str
    window_prefix: str
    window: Iface | None
    gen_applied: str | None
    gen_target: str | None
    gw_interface: str
    slots: tuple[Slot, ...]
    strays: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Gateway:
    """Интерфейсы шлюза по настройкам и по юниту обвязки; `unit_env` — `None`, когда юнита нет."""
    link_name: str
    link: Iface | None
    uplink_name: str
    uplink: Iface | None
    unit_env: dict[str, str] | None
    unit_conf: str


# ── файл awg-quick ──────────────────────────────────────────────────────────

def _split(value: str) -> list[str]:
    return [v for v in (x.strip() for x in value.split(",")) if v]


def parse(path: str, text: str) -> Iface:
    own: dict[str, list[str]] = {}
    peers: list[dict[str, list[str]]] = []
    at: dict[str, list[str]] | None = None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        if line.lower() == "[interface]":
            at = own
        elif line.lower() == "[peer]":
            at = {}
            peers.append(at)
        else:
            name, eq, value = line.partition("=")
            if at is None or not eq or not name.strip():
                raise SourceError(path, "unreadable", f"line {n}")
            at.setdefault(name.strip().lower(), []).append(value.strip())

    def one(section: dict[str, list[str]], name: str, required: bool = False) -> str:
        found = section.get(name, [])
        if len(found) > 1 or (required and not (found and found[0])):
            raise SourceError(path, "unreadable", name)
        return found[0] if found else ""

    def many(section: dict[str, list[str]], name: str) -> tuple[str, ...]:
        return tuple(v for one_line in section.get(name, []) for v in _split(one_line))

    port = one(own, "listenport")
    if port and not (port.isascii() and port.isdigit() and 0 < int(port) < 65536):
        raise SourceError(path, "unreadable", "listenport")
    key = one(own, "privatekey", required=True)
    return Iface(path, many(own, "address"), int(port) if port else None, hashlib.sha256(key.encode()).hexdigest()[:16],
                 tuple(Peer(one(p, "publickey", required=True), many(p, "allowedips"), one(p, "endpoint")) for p in peers))


def _iface(tree: Tree, where: str, name: str) -> Iface | None:
    """Файл интерфейса `name`; нет файла или имени — `None`, имя не по форме — отказ (оно станет путём)."""
    if not name:
        return None
    if not _IF_NAME.fullmatch(name) or name in (".", ".."):
        raise SourceError(where, "unreadable", "interface name")
    path = f"{where}/{name}.conf"
    text = tree.text(path)
    return None if text is None else parse(path, text)


# ── настройки ───────────────────────────────────────────────────────────────

def _setting(conf: Conf, name: str, default: str) -> str:
    """Строка настройки, как её читал код 4.2.0: нет ключа — умолчание, пустое значение — пусто."""
    value = conf.get(name) if conf.has(name) else default
    return "" if value is None else str(value).strip()


def _dir(conf: Conf, name: str) -> str:
    """Каталог из настроек: прямой путь от корня, иначе отказ — по нему пойдёт root."""
    where = _setting(conf, name, CONF_DIR).rstrip("/")
    if not _DIR.fullmatch(where) or {".", ".."} & set(where.split("/")):
        raise SourceError(name, "unreadable", "path")
    return where


def _unit_path(conf: Conf) -> str:
    name = _setting(conf, "app.gateway.unit", GW_UNIT)
    if not _UNIT_NAME.fullmatch(name):
        raise SourceError("app.gateway.unit", "unreadable", "unit name")
    return f"{_UNITS}/{name}"


def server(conf: Conf, base: Base, tree: Tree) -> Server:
    where = _dir(conf, "app.awg.conf_dir")
    name = _setting(conf, "app.awg.interface", MAIN_IF)
    window = _setting(conf, "app.awg.migration_interface", "")
    ifaces = {name: _iface(tree, where, name), window: _iface(tree, where, window)}
    have = {n: {p.public for p in i.peers} if i else set() for n, i in ifaces.items()}
    strays = tuple(int(str(d["id"])) for d in base.rows("devices", ("id", "iface", "public_key"))
                   if d["public_key"] not in have.get(str(d["iface"] or name), set()))
    slots = tuple(Slot(int(str(r["id"])), str(r["link_if"]), _iface(tree, where, str(r["link_if"])))
                  for r in base.rows("gateways", ("id", "link_if")))
    gen = env.read(tree, AWG_STATE)
    return Server(name=name, main=ifaces[name], window_name=window,
                  window_prefix=_setting(conf, "app.awg.migration_subnet_prefix", ""),
                  window=ifaces[window] if window else None,
                  gen_applied=gen.get("AWG_GENERATION_APPLIED") if gen else None,
                  gen_target=gen.get("AWG_GENERATION_TARGET") if gen else None,
                  gw_interface=_setting(conf, "app.routing.gw_interface", ""), slots=slots, strays=strays)


# ── шлюз ────────────────────────────────────────────────────────────────────

_UNIT_ENV: Final = re.compile(r'Environment=(?:"([A-Z0-9_]+)=([^"]*)"|([A-Z0-9_]+)=(\S*))')


def _unit(text: str) -> tuple[dict[str, str], str]:
    """Строки `Environment=` юнита обвязки и путь конфига линка, с которым он зовёт скрипт."""
    found: dict[str, str] = {}
    called = ""
    for line in (x.strip() for x in text.splitlines()):
        if m := _UNIT_ENV.fullmatch(line):
            found[m[1] or m[3]] = m[2] if m[1] else m[4]
        elif line.startswith("ExecStart=") and "--apply" in (words := line.split()):
            called = words[-1]
    return found, called


def gateway(conf: Conf, tree: Tree) -> Gateway:
    where = _dir(conf, "app.gateway.conf_dir")
    link = _setting(conf, "app.gateway.link_interface", LINK_IF)
    status = env.read(tree, GW_STATUS)
    uplink = _setting(conf, "app.gateway.uplink_interface", "") or (status and status.get("UPLINK_IF")) or ""
    unit = tree.text(_unit_path(conf))
    unit_env, called = _unit(unit) if unit is not None else (None, "")
    return Gateway(link_name=link, link=_iface(tree, where, link), uplink_name=uplink,
                   uplink=_iface(tree, where, uplink), unit_env=unit_env, unit_conf=called)
