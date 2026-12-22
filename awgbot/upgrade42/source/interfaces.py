"""interfaces.py — интерфейсы AWG установки 4.2.0: файлы awg-quick, настройки и база рядом, без суда о расхождениях.

Файл разбирается, а не исполняется. Секции складываются, как у awg-quick: адресов может быть несколько — строками и
через запятую, секций `[Peer]` — сколько угодно; повтор того, что бывает одним (ключ, порт), и строка не по форме —
отказ. Закрытого ключа в фактах нет: сравнивать нужно открытые, а он здесь — только «есть и какой отпечаток».
"""
from __future__ import annotations

import hashlib
import re
import shlex
from dataclasses import dataclass, field
from typing import Final, NamedTuple

from ..catalog import Role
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
# строки awg-quick и awg, которые человек дописывает сам: модель интерфейса 5.0.0 их не держит
_HAND: Final = {x.lower(): x for x in ("PreUp", "PostUp", "PreDown", "PostDown", "Table", "DNS", "FwMark", "SaveConfig")}
# у пира 5.0.0 держит только ключ, общий ключ и адрес
_HAND_PEER: Final = {x.lower(): x for x in ("Endpoint", "PersistentKeepalive")}
PROBES: Final = "169.254.88."                              # /24 зондов кворума: их пиры уйдут до переключения
_UNIT_NAME: Final = re.compile(r"[A-Za-z0-9_@:-][A-Za-z0-9_.@:-]*\.service")


class Peer(NamedTuple):
    public: str
    allowed: tuple[str, ...]
    endpoint: str

    def probe(self) -> bool:
        """Зонд кворума: все адреса — в его блоке."""
        return bool(self.allowed) and all(a.startswith(PROBES) for a in self.allowed)


class Iface(NamedTuple):
    """Файл интерфейса. `key_print` — отпечаток закрытого ключа: у двух интерфейсов он совпадать не должен;
    `hand` — имена строк, дописанных человеком: у интерфейса и у пиров, каждое один раз."""
    path: str
    addresses: tuple[str, ...]
    port: int | None
    key_print: str
    peers: tuple[Peer, ...]
    hand: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Slot:
    id: int
    link_if: str
    conf: Iface | None


@dataclass(frozen=True, slots=True)
class Server:
    """Интерфейсы сервера. `conf` интерфейса — `None`, когда файла нет; поля окна пусты, когда ключ не задан; `strays` —
    устройства базы, чьего пира нет в файле их интерфейса; пир, заведённый мимо сервера (закрытого ключа в базе нет), не в
    счёт: 4.2.0 сама убирает его запись следом за файлом."""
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

    def own(self) -> tuple[Iface, ...]:
        """Интерфейсы пользователей: основной и окно переезда."""
        return tuple(i for i in (self.main, self.window) if i)


@dataclass(frozen=True, slots=True)
class Gateway:
    """Интерфейсы шлюза по настройкам и по юниту обвязки. `unit_env` — `None`, когда юнита нет; в `repr` его нет: прежние
    выпуски держали в юните закрытый ключ. `drop_ins` — дополнения юнита, положенные человеком: их значения в
    `unit_env` не входят."""
    link_name: str
    link: Iface | None
    uplink_name: str
    uplink: Iface | None
    unit_env: dict[str, str] | None = field(repr=False)
    unit_conf: str
    drop_ins: tuple[str, ...]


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
    found = tuple(Peer(one(p, "publickey", required=True), many(p, "allowedips"), one(p, "endpoint")) for p in peers)
    by_peers = dict.fromkeys(_HAND_PEER[name] for p, peer in zip(peers, found) if not peer.probe() for name in p if name in _HAND_PEER)
    return Iface(path, many(own, "address"), int(port) if port else None, hashlib.sha256(key.encode()).hexdigest()[:16],
                 found, (*(_HAND[name] for name in own if name in _HAND), *by_peers))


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

def setting(conf: Conf, name: str, default: str) -> str:
    """Строка настройки, как её читал код 4.2.0: нет ключа — умолчание, пустое значение — пусто."""
    value = conf.get(name) if conf.has(name) else default
    return "" if value is None else str(value).strip()


def directory(conf: Conf, role: Role) -> str:
    """Каталог конфигов AWG из настроек: прямой путь от корня, иначе отказ — по нему пойдёт root."""
    name = "app.awg.conf_dir" if role == "server" else "app.gateway.conf_dir"
    where = setting(conf, name, CONF_DIR).rstrip("/")
    if not _DIR.fullmatch(where) or {".", ".."} & set(where.split("/")):
        raise SourceError(name, "unreadable", "path")
    return where


def unknown_peers(found: Server, base: Base) -> int:
    """Сколько пиров в файлах интерфейсов пользователей сверх устройств базы; зонды кворума — не в счёт."""
    known = {d["public_key"] for d in base.rows("devices", ("public_key",))}
    return sum(p.public not in known and not p.probe() for i in found.own() for p in i.peers)


def _unit_path(conf: Conf) -> str:
    name = setting(conf, "app.gateway.unit", GW_UNIT)
    if not _UNIT_NAME.fullmatch(name):
        raise SourceError("app.gateway.unit", "unreadable", "unit name")
    return f"{_UNITS}/{name}"


def server(conf: Conf, base: Base, tree: Tree) -> Server:
    where = directory(conf, "server")
    name = setting(conf, "app.awg.interface", MAIN_IF)
    window = setting(conf, "app.awg.migration_interface", "")
    ifaces = {name: _iface(tree, where, name), window: _iface(tree, where, window)}
    have = {n: {p.public for p in i.peers} if i else set() for n, i in ifaces.items()}
    strays = tuple(int(str(d["id"])) for d in base.rows("devices", ("id", "iface", "public_key", "private_key"))
                   if d["private_key"] and d["public_key"] not in have.get(str(d["iface"] or name), set()))
    slots = tuple(Slot(int(str(r["id"])), str(r["link_if"]), _iface(tree, where, str(r["link_if"])))
                  for r in base.rows("gateways", ("id", "link_if")))
    gen = env.read(tree, AWG_STATE)
    return Server(name=name, main=ifaces[name], window_name=window,
                  window_prefix=setting(conf, "app.awg.migration_subnet_prefix", ""),
                  window=ifaces[window] if window else None,
                  gen_applied=gen.sure(AWG_STATE, "AWG_GENERATION_APPLIED") if gen else None,
                  gen_target=gen.sure(AWG_STATE, "AWG_GENERATION_TARGET") if gen else None,
                  gw_interface=setting(conf, "app.routing.gw_interface", ""), slots=slots, strays=strays)


# ── шлюз ────────────────────────────────────────────────────────────────────

_ENV_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _assigned(path: str, n: int, value: str) -> dict[str, str]:
    """Присваивания одной строки `Environment=`: их бывает несколько, в кавычках и без. С этими значениями обвязка
    заработает снова, поэтому непонятная строка — отказ; `%` и `\\` systemd раскрывает сам, здесь их не угадать."""
    try:
        words = shlex.split(value)
    except ValueError:
        words = [""]
    found = {name: rest for name, eq, rest in (w.partition("=") for w in words) if eq and _ENV_NAME.fullmatch(name)}
    if len(found) != len(words) or "%" in value or "\\" in value:
        raise SourceError(path, "unreadable", f"line {n}")
    return found


def _unit(path: str, text: str) -> tuple[dict[str, str], str]:
    """Переменные юнита обвязки, как их сложит systemd (позднее — поверх, пустая строка — всё прочь), и путь конфига
    линка, с которым юнит зовёт скрипт."""
    found: dict[str, str] = {}
    called = ""
    for n, line in enumerate((x.strip() for x in text.splitlines()), 1):
        name, _eq, value = (x.strip() for x in line.partition("="))          # пробелы у «=» systemd не считает
        if name == "Environment":
            found = {**found, **_assigned(path, n, value)} if value else {}
        elif name == "ExecStart" and "--apply" in (words := line.split()):
            called = words[-1]
    return found, called


def gateway(conf: Conf, tree: Tree) -> Gateway:
    where = directory(conf, "gateway")
    link = setting(conf, "app.gateway.link_interface", LINK_IF)
    status = env.read(tree, GW_STATUS)
    uplink = setting(conf, "app.gateway.uplink_interface", "")
    if not uplink and status:
        uplink = status.sure(GW_STATUS, "UPLINK_IF") or ""
    path = _unit_path(conf)
    unit = tree.text(path)
    unit_env, called = _unit(path, unit) if unit is not None else (None, "")
    return Gateway(link_name=link, link=_iface(tree, where, link), uplink_name=uplink,
                   uplink=_iface(tree, where, uplink), unit_env=unit_env, unit_conf=called,
                   drop_ins=tuple(n for n in tree.names(f"{path}.d") or {} if n.endswith(".conf")))
