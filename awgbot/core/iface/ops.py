"""ops.py — исполнение операций модуля iface: чтения здесь, правка — `edit.py`, рождение и уход
интерфейса сервера — `life.py`, слежение за правкой — `revs.py`; конфиги и модели — `access.py`.

Чтения интерфейса сервера (`params`, `addrs`, `heads`) отвечают из его модели — с секцией
`[Interface]` файла (она истина, модель ведёт пиры); `addrs` и `params` при `stage="live"`
заводят модель из файла, если её нет; `params` при `stage="next"` читает новые ключи из
`<имя>.conf.next` и модели не заводит, `heads` — тоже: имён он не называет, и конфиг без
модели отдаёт по файлу.
`conf_peers` и `allowed` читают файл — по ним вызывающий видит ручную правку пиров. Состояние ядра (`names`, `show`,
`handshake`, `handshakes`, `live_addrs`) конфига на диске не требует. `conf_wait` несёт запись последнего приёма модели из
файла (`left`): что модель не взяла и где прежний файл.
"""
from __future__ import annotations

import dataclasses
import ipaddress
import json
import re
import time
from typing import Any, Callable, Final

from awgbot.core.iface import conf, life, pubkey, store
from awgbot.core.iface._res import PSK_NAME, WORDS
from awgbot.core.iface.access import READ_S, Confs
from awgbot.core.iface.edit import Edit
from awgbot.core.iface.model import (CONFS, LINE_VALUE, LINKS, OPT_VALUE, ConfChange, ConfHead,
                                     ConfPeer, ConfRev, ConfStage, Defined, Handshake, LinkAddrs,
                                     Opt, Params, Peer, PeerSeen, PeerState)
from awgbot.core.job.model import JobId, Started
from awgbot.core.os import awgdump as dump
from awgbot.core.os.halt import Halt
from awgbot.core.os.host import Host, exit_failed, read_failed
from awgbot.core.os.jobs import Jobs
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, IfAddr4, IfName, Port, WgKey, WgPriv

# адрес второй стороны пира: адрес IPv4 с портом или IPv6 в скобках с портом. Имя здесь не годится:
# ядро разрешило бы его само один раз — а операция для того и есть, чтобы ставить новый адрес за именем
_ENDPOINT: Final = re.compile(r"(?:(?P<v4>[0-9.]{7,15})|\[(?P<v6>[0-9A-Fa-f:.]{2,45})\]):(?P<port>[1-9][0-9]{0,4})")
_ANY: Final = frozenset(range(256))
_EINVAL: Final = OSError(22, "shape")


class Iface:
    def __init__(self, host: Host, awg_dir: str, *, models: store.Store | None, jobs: Jobs, scripts: str | None,
                 watch_dir: str | None = None, clock: Callable[[], float] = time.monotonic,
                 scale: float = 1.0, halt: Halt | None = None) -> None:
        """`models` — модели интерфейсов сервера (`None` — шлюз); `jobs` и
        `scripts` (каталог скриптов поставки) нужны одной операции — `define`; `watch_dir` —
        настоящий путь каталога конфигов для наблюдения; `scale` — множитель своих ожиданий;
        `halt` — начало остановки службы хоста."""
        self._c: Final = Confs(host, awg_dir, models, watch_dir=watch_dir, clock=clock, scale=scale, halt=halt)
        self._edit: Final = Edit(self._c)
        self._life: Final = life.Life(host, awg_dir, jobs=jobs, scripts=scripts, accept=self._edit.adopt,
                                      models=models, scale=scale)

    # ── ядро ────────────────────────────────────────────────────────────────
    def names(self) -> tuple[IfName, ...]:
        done = self._c.host.run(["awg", "show", "interfaces"], timeout=READ_S)
        return tuple(IfName(n) for n in done.out.split() if SHAPES[IfName](n))

    def show(self, iface: IfName) -> tuple[PeerState, ...]:
        # Состояние ядра, конфиг на диске не нужен (интерфейсы, поднятые скриптами, держат
        # конфиг не здесь). Слова `all` и `interfaces` по форме — имена, а
        # программе они значат «все интерфейсы хоста» с их закрытыми ключами — не имена.
        if iface in WORDS:
            raise invalid("iface", "unknown")
        # вывод начинается с закрытого ключа интерфейса и несёт общие ключи пиров — в отказ не идёт
        return dump.parse(self._c.secret(["awg", "show", iface, "dump"], READ_S).out)

    def handshake(self, iface: IfName) -> Handshake:
        if iface in WORDS:                              # программе это «все интерфейсы хоста», а не имя
            raise invalid("iface", "unknown")
        done = self._c.host.run(["awg", "show", iface, "latest-handshakes"], timeout=READ_S, ok=_ANY)
        if done.code != 0:
            if self._c.host.run(["ip", "link", "show", "dev", iface], timeout=READ_S, ok=_ANY).code != 0:
                return Handshake(False, None)
            raise exit_failed("awg", done)
        best = 0
        for line in done.out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                best = max(best, int(parts[1]))
        return Handshake(True, best or None)

    def handshakes(self) -> tuple[PeerSeen, ...]:
        # `all` здесь — слово программы: с `latest-handshakes` она печатает только имя, открытый ключ пира и момент
        done = self._c.host.run(["awg", "show", "all", "latest-handshakes"], timeout=READ_S)
        out: list[PeerSeen] = []
        for line in done.out.splitlines():
            if not line.strip():
                continue
            f = line.split("\t")
            if len(f) != 3 or not (f[2].isascii() and f[2].isdigit()):
                raise ApiError("failed", {"why": "output", "program": "awg"})
            if SHAPES[IfName](f[0]):                    # имя не по форме — не интерфейс продукта, как у `names`
                out.append(PeerSeen(IfName(f[0]), WgKey(f[1]), int(f[2]) or None))
        return tuple(out)

    def live_addrs(self, iface: IfName) -> tuple[IfAddr4, ...]:
        done = self._c.host.run(["ip", "-j", "-4", "addr", "show", "dev", iface], timeout=READ_S, ok=_ANY)
        if done.code != 0:
            return ()
        return tuple(a for link in _links(done.out) for a in link.addrs)

    def addrs_all(self) -> tuple[LinkAddrs, ...]:
        done = self._c.host.run(["ip", "-j", "-4", "addr", "show"], timeout=READ_S)
        return _links(done.out)[:LINKS]

    # ── конфиг и модель ─────────────────────────────────────────────────────
    def params(self, iface: IfName, stage: ConfStage = "live") -> Params:
        if stage not in ("live", "next"):
            raise invalid("stage", "unknown")
        model = self._c.model(iface) if stage == "live" else None
        if model is not None:
            priv: str | None = model.priv
            port: int | None = model.port
            opts = tuple(Opt(o.key, o.value) for o in model.opts)
        else:
            text = self._c.text(iface, ".next" if stage == "next" else "")
            priv = conf.param(text, "PrivateKey", commented=False)
            raw_port = conf.param(text, "ListenPort", commented=False)
            port = int(raw_port) if raw_port and raw_port.isdigit() and 0 < int(raw_port) < 65536 else None
            opts = tuple(Opt(key, value) for key in conf.OBF_KEYS if (value := conf.param(text, key)) is not None)
        if not priv:
            raise ApiError("failed", {"why": "no_private_key"})
        pub = pubkey.pub_of(priv)
        if any(len(o.value) > OPT_VALUE for o in opts):
            # обрезанный параметр дал бы конфиг устройства, который молча не подключается
            raise ApiError("limit", {"why": "opt_value", "max": OPT_VALUE})
        return Params(pub, Port(port) if port is not None else None, opts)

    def conf_peers(self, iface: IfName) -> tuple[ConfPeer, ...]:
        return conf.peers_of(conf.split(self._c.text(iface))[1])

    def allowed(self, iface: IfName) -> tuple[str, ...]:
        return conf.allowed_lines(conf.split(self._c.text(iface))[1])

    def addrs(self, iface: IfName) -> tuple[str, ...]:
        model = self._c.model(iface)
        if model is not None:
            return tuple(a[:LINE_VALUE] for a in model.addrs)
        return conf.addr_lines(self._c.text(iface))

    def heads(self) -> tuple[ConfHead, ...]:
        out: list[ConfHead] = []
        for entry in self._c.host.names(self._c.dir):
            name = entry.removesuffix(".conf")
            if name == entry or not SHAPES[IfName](name):
                continue                                         # не конфиг интерфейса: имя не по форме
            model = self._c.held(name)
            raw = self._c.raw(name) if model is None else None
            if model is None and raw is None:
                continue                                         # убран между перечнем и чтением; каталог с таким именем
            if len(out) == CONFS:
                raise ApiError("limit", {"why": "confs", "max": CONFS})
            if model is not None:
                out.append(ConfHead(IfName(name), model.port, False, False, tuple(a[:LINE_VALUE] for a in model.addrs)))
            elif raw is not None:
                out.append(conf.head_of(IfName(name), raw.decode("utf-8", "surrogateescape")))
        return tuple(out)

    def psk(self) -> WgPriv:
        path = f"{self._c.dir}/{PSK_NAME}"
        try:
            text = self._c.host.read(path, limit=4096).decode("utf-8", "replace").strip()
        except FileNotFoundError:
            raise invalid("psk", "unknown") from None
        except ApiError:
            raise read_failed(path, _EINVAL) from None          # длиннее предела — не ключ
        except OSError as e:
            raise read_failed(path, e) from None
        if not SHAPES[WgPriv](text):
            raise read_failed(path, _EINVAL)
        return WgPriv(text)

    def conf_wait(self, iface: IfName, seen: ConfRev | None, seconds: int) -> ConfChange:
        # интерфейс знают и по отметке, которую служба хоста сама выдала: пропавший файл — правка, а не «нет»
        if iface in WORDS or not (self._c.known(iface) or self._c.revs.issued(iface, seen)):
            raise invalid("iface", "unknown")
        # запись приёма — в каждом ответе: агент узнаёт о приёме, когда бы ни спросил, и говорит о нём по отметке
        return dataclasses.replace(self._c.revs.wait(iface, seen, float(seconds)), left=self._c.left(iface))

    # ── правка ──────────────────────────────────────────────────────────────
    def peer_put(self, iface: IfName, peer: Peer) -> bool:
        return self._edit.peer_put(iface, peer)

    def rebuild(self, iface: IfName, back: tuple[Peer, ...]) -> bool:
        return self._edit.rebuild(iface, back)

    def peer_del(self, iface: IfName, pub: WgKey) -> bool:
        return self._edit.peer_del(iface, pub)

    def peer_renew(self, iface: IfName, pub: WgKey) -> bool:
        return self._edit.peer_renew(iface, pub)

    def peer_endpoint_live(self, iface: IfName, pub: WgKey, endpoint: str) -> None:
        if not _endpoint_ok(endpoint):
            raise invalid("endpoint", "shape")
        if not self._c.host.exists(self._c.path(iface)):
            raise invalid("iface", "unknown")
        self._c.secret(["awg", "set", iface, "peer", pub, "endpoint", endpoint], READ_S)

    def rebind(self, iface: IfName) -> bool:
        if not self._c.host.exists(self._c.path(iface)):
            raise invalid("iface", "unknown")
        if conf.param(self._c.text(iface), "ListenPort", commented=False):
            return False
        self._c.secret(["awg", "set", iface, "listen-port", "0"], READ_S)
        return True

    def restart(self, iface: IfName) -> None:
        self._edit.restart(iface)

    # ── рождение и уход интерфейса сервера (`life.py`) ──────────────────────
    def define(self, iface: IfName, subnet_prefix: str, listen_port: Port | None) -> Started:
        return self._life.define(iface, subnet_prefix, listen_port)

    def define_result(self, job: JobId) -> Defined:
        return self._life.result(job)

    def retire(self, iface: IfName) -> bool:
        life.server_name(iface)                                  # до замка: имя линка замок не заводит
        return self._life.retire(iface, self._c.lock(iface))

    # ── шаг старта ──────────────────────────────────────────────────────────
    def start(self) -> None:
        self._edit.start()


def _endpoint_ok(text: str) -> bool:
    found = _ENDPOINT.fullmatch(text)
    if found is None or int(found["port"]) > 65535:
        return False
    try:
        if found["v4"] is not None:
            ipaddress.IPv4Address(found["v4"])
        else:
            ipaddress.IPv6Address(found["v6"])
    except ValueError:
        return False
    return True


def _links(text: str) -> tuple[LinkAddrs, ...]:
    """Интерфейсы с адресами IPv4 из `ip -j -4 addr show`: имя не по форме —
    интерфейс пропущен, адрес не по форме — пропущен адрес."""
    try:
        got: Any = json.loads(text or "[]")
    except ValueError:
        raise ApiError("failed", {"why": "output", "program": "ip"}) from None
    out: list[LinkAddrs] = []
    for link in got if isinstance(got, list) else []:
        if not isinstance(link, dict) or not SHAPES[IfName](link.get("ifname")):
            continue
        addrs: list[IfAddr4] = []
        for a in link.get("addr_info") or []:
            if isinstance(a, dict) and a.get("family") == "inet" and isinstance(a.get("local"), str):
                cidr = f"{a['local']}/{a.get('prefixlen', 32)}"
                if SHAPES[IfAddr4](cidr):
                    addrs.append(IfAddr4(cidr))
        out.append(LinkAddrs(IfName(str(link["ifname"])), tuple(addrs)))
    return tuple(out)


__all__ = ["Iface"]
