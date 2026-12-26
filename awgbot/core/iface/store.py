"""store.py — модель интерфейса сервера: состояние службы хоста, из которого собирается его конфиг.

Модель — закрытый ключ, строки `Address` по порядку, порт приёма, MTU, параметры протокола
как записаны (значение и закомментирован ли: `I1`…`I5` у сервера бывают закомментированы,
а конфигам устройств нужны) и пиры — ключ, общий ключ, один адрес `/32`. Файл конфига —
производное: `render` собирает его целиком, под шапкой «собран службой хоста» (`conf.HEAD_NOTE`); строк вне
модели (хуки awg-quick, `Table`, `DNS`, комментарии, незнакомые ключи) в нём нет.

Модель лежит файлом на интерфейс в каталоге состояния службы хоста (`<state>/iface/`,
каталог 0700, файл 0600: в нём те же секреты, что в самом конфиге). Нет модели, а конфиг
есть — она принимается из файла (`of_text`) целиком, с пирами, при первой операции агента,
назвавшей имя: первая установка, восстановление копии и возврат по снимку кладут конфиг мимо
службы хоста и снимают модель. Принятый файл служба хоста сохраняет рядом (`prev.Prev`, поле `prev`).
Файл модели есть, а не по форме этого выпуска (откат между выпусками, оборванная запись) —
для приёма это то же, что модели нет (`Unformed`; решает `access.Confs.model`).
Модель есть — секция `[Interface]` файла всё равно истина: разошедшиеся с ней значения
секции переносятся в модель (`with_head`), пиры модель ведёт сама. Пир не по правилу
(ключ не по форме, не ровно один `/32` из сетей адресов интерфейса) в модель не идёт.
"""
from __future__ import annotations

import ipaddress
import json
import logging
from dataclasses import dataclass, replace
from typing import Any, Final

from awgbot.core.iface import conf
from awgbot.core.iface._res import MODELS
from awgbot.core.iface.prev import Prev
from awgbot.core.os.host import Host, read_failed, write_failed
from awgbot.proto.types import SHAPES, IfName, WgKey, WgPriv

log = logging.getLogger("awgbot.core")

FORMAT: Final = 1                        # форма файла модели
MTU_MIN: Final = 576
MTU_MAX: Final = 9000


@dataclass(frozen=True)
class Opt:
    """Параметр протокола как записан: значение и закомментирован ли."""
    key: str
    value: str
    commented: bool = False


@dataclass(frozen=True)
class ModelPeer:
    pub: str
    psk: str | None
    ip: str                              # адрес без длины префикса: в конфиге — `ip/32`


@dataclass(frozen=True)
class Model:
    priv: str
    addrs: tuple[str, ...]               # значения строк `Address` по порядку; первая — адрес интерфейса
    port: int | None
    mtu: int | None
    opts: tuple[Opt, ...]
    peers: tuple[ModelPeer, ...]

    def nets(self) -> tuple[ipaddress.IPv4Network, ...]:
        return conf.nets_of(self.addrs)

    def has(self, pub: str) -> bool:
        return any(p.pub == pub for p in self.peers)

    def with_peers(self, peers: tuple[ModelPeer, ...]) -> "Model":
        return replace(self, peers=peers)


def peer_ip(nets: tuple[ipaddress.IPv4Network, ...], ips: tuple[str, ...]) -> str | None:
    """Адрес пира по правилу интерфейса сервера: ровно один, `/32` и из сетей адресов самого
    интерфейса; иначе `None`. Шире (подсеть, весь интернет) или чужое — и пир забрал бы на
    себя трафик других устройств; решает это служба хоста, а не тот, кто просит."""
    if len(ips) != 1:
        return None
    try:
        want = ipaddress.IPv4Network(ips[0].strip(), strict=True)
    except ValueError:
        return None
    if want.prefixlen != 32 or not any(want.subnet_of(net) for net in nets):
        return None
    return str(want.network_address)


def of_text(text: str) -> tuple[Model | None, int]:
    """Модель из текста конфига и число пиров, не прошедших правило. Нет закрытого ключа или
    первая строка `Address` либо порт не по форме — модели нет (`None`)."""
    header, blocks = conf.split(text)
    priv = conf.param(header, "PrivateKey", commented=False)
    addrs = conf.addr_lines(header)
    if not priv or not SHAPES[WgPriv](priv) or not addrs or not _first_ok(addrs[0]):
        return None, 0
    port_text = conf.param(header, "ListenPort", commented=False) or ""
    port = int(port_text) if port_text.isascii() and port_text.isdigit() and 0 < int(port_text) < 65536 else None
    if port is None and port_text not in ("", "0"):
        return None, 0                               # порт назван, а не прочитан: собранный без него файл сменил бы порт всем
    mtu_text = conf.param(header, "MTU", commented=False) or ""
    mtu = int(mtu_text) if mtu_text.isascii() and mtu_text.isdigit() and MTU_MIN <= int(mtu_text) <= MTU_MAX else None
    opts: list[Opt] = []
    for key in conf.OBF_KEYS:
        live = conf.param(header, key, commented=False)
        if live is not None:
            opts.append(Opt(key, live))
            continue
        hidden = conf.param(header, key)
        if hidden is not None:
            opts.append(Opt(key, hidden, commented=True))
    nets = conf.nets_of(addrs)
    peers: list[ModelPeer] = []
    rejected = 0
    for block in blocks:
        pub = block.pub
        psk = conf.block_value(block, "PresharedKey")
        allowed = conf.block_value(block, "AllowedIPs") or ""
        ip = peer_ip(nets, tuple(a for a in allowed.split("#", 1)[0].split(",") if a.strip()))
        if (pub is None or not SHAPES[WgKey](pub) or ip is None or (psk is not None and not SHAPES[WgPriv](psk))
                or any(p.pub == pub for p in peers)):
            rejected += 1
            continue
        peers.append(ModelPeer(pub, psk or None, ip))
    return Model(priv, addrs, port, mtu, tuple(opts), tuple(peers)), rejected


def same_head(a: Model, b: Model) -> bool:
    """Секции `[Interface]` двух моделей совпадают (пиры не в счёт)."""
    return (a.priv, a.addrs, a.port, a.mtu, a.opts) == (b.priv, b.addrs, b.port, b.mtu, b.opts)


def with_head(model: Model, head: Model) -> Model:
    """Модель с секцией `[Interface]` из `head` и своими пирами."""
    return replace(model, priv=head.priv, addrs=head.addrs, port=head.port, mtu=head.mtu, opts=head.opts)


def head_diff(a: Model, b: Model) -> tuple[str, ...]:
    """Имена разошедшихся значений секции — для журнала, без самих значений (в них ключ)."""
    names = (("PrivateKey", a.priv != b.priv), ("Address", a.addrs != b.addrs), ("ListenPort", a.port != b.port),
             ("MTU", a.mtu != b.mtu), ("параметры протокола", a.opts != b.opts))
    return tuple(name for name, differs in names if differs)


def _first_ok(value: str) -> bool:
    try:
        ipaddress.IPv4Interface(value.split("#", 1)[0].split(",")[0].strip())
    except ValueError:
        return False
    return True


def render(model: Model) -> str:
    """Конфиг интерфейса сервера целиком из модели."""
    lines = [*conf.HEAD_NOTE, "[Interface]", *(f"Address = {a}" for a in model.addrs)]
    if model.port is not None:
        lines.append(f"ListenPort = {model.port}")
    lines.append(f"PrivateKey = {model.priv}")
    if model.mtu is not None:
        lines.append(f"MTU = {model.mtu}")
    lines.extend(f"{'# ' if o.commented else ''}{o.key} = {o.value}" for o in model.opts)
    for p in model.peers:
        lines.extend(("", "[Peer]", f"PublicKey = {p.pub}"))
        if p.psk is not None:
            lines.append(f"PresharedKey = {p.psk}")
        lines.append(f"AllowedIPs = {p.ip}/32")
    return "\n".join(lines) + "\n"


class Unformed(Exception):
    """Файл модели прочитан, но не по форме этого выпуска (формат, ключи, значения)."""


class Store:
    """Модели интерфейсов сервера в каталоге состояния службы хоста (путь хоста)."""

    def __init__(self, host: Host, state: str) -> None:
        self._host: Final = host
        self._dir: Final = f"{state.rstrip('/')}/{MODELS}"
        self.prev: Final = Prev(host, state)

    def path(self, iface: str) -> str:
        return f"{self._dir}/{iface}.json"

    def names(self) -> tuple[str, ...]:
        """Имена интерфейсов, у которых лежит файл модели, — и не по форме этого выпуска тоже: набор
        этих файлов и есть перечень интерфейсов сервера, которые называл агент. Каталога нет — пусто."""
        return tuple(name for entry in self._host.names(self._dir)
                     if (name := entry.removesuffix(".json")) != entry and SHAPES[IfName](name))

    def load(self, iface: str) -> Model | None:
        """Модель интерфейса; нет — `None`. Не прочитана или не по форме — `failed{why: read, path}`."""
        try:
            return self.peek(iface)
        except Unformed:
            raise read_failed(self.path(iface), OSError(22, "model")) from None

    def peek(self, iface: str) -> Model | None:
        """Как `load`, но файл, прочитанный и не по форме, — `Unformed`, а не отказ: такой модели
        можно не держаться и принять её заново из конфига. Не прочитан с диска — `failed{why: read}`:
        сбой чтения — не повод переписывать модель."""
        path = self.path(iface)
        try:
            raw = self._host.read(path)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(path, e) from None
        try:
            return _decode(json.loads(raw.decode("utf-8")))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Unformed(path) from None

    def save(self, iface: str, model: Model) -> None:
        path = self.path(iface)
        try:
            self._host.mkdir(self._dir.rsplit("/", 1)[0], mode=0o700)
            self._host.mkdir(self._dir, mode=0o700)
            self._host.write(path, json.dumps(_encode(model), separators=(",", ":")).encode("utf-8"), mode=0o600)
        except OSError as e:
            raise write_failed(path, e) from None

    def drop(self, iface: str) -> None:
        self._host.remove(self.path(iface))


def _encode(m: Model) -> dict[str, Any]:
    return {"format": FORMAT, "priv": m.priv, "addrs": list(m.addrs), "port": m.port, "mtu": m.mtu,
            "opts": [[o.key, o.value, o.commented] for o in m.opts],
            "peers": [[p.pub, p.psk, p.ip] for p in m.peers]}


def _decode(d: dict[str, Any]) -> Model:
    if d["format"] != FORMAT or not SHAPES[WgPriv](d["priv"]):
        raise ValueError("model")
    port, mtu = d["port"], d["mtu"]
    if port is not None and not (isinstance(port, int) and 0 < port < 65536):
        raise ValueError("port")
    if mtu is not None and not (isinstance(mtu, int) and MTU_MIN <= mtu <= MTU_MAX):
        raise ValueError("mtu")
    addrs = tuple(str(a) for a in d["addrs"])
    if not addrs or not _first_ok(addrs[0]):
        raise ValueError("addrs")
    opts = tuple(Opt(str(k), str(v), bool(c)) for k, v, c in d["opts"])
    peers = tuple(ModelPeer(str(pub), None if psk is None else str(psk), str(ip)) for pub, psk, ip in d["peers"])
    for p in peers:
        if not SHAPES[WgKey](p.pub) or (p.psk is not None and not SHAPES[WgPriv](p.psk)):
            raise ValueError("peer")
        ipaddress.IPv4Address(p.ip)
    return Model(str(d["priv"]), addrs, port, mtu, opts, peers)


__all__ = ["FORMAT", "Unformed", "Opt", "ModelPeer", "Model", "peer_ip", "of_text", "same_head", "with_head", "head_diff",
           "render", "Store"]
