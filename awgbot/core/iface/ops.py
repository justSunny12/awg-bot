"""ops.py — исполнение операций модуля iface: чтения здесь, правка — `edit.py`, рождение и уход
интерфейса сервера — `life.py`, слежение за правкой — `revs.py`; конфиги и модели — `access.py`.

Чтения интерфейса сервера (`params`, `addrs`, `heads`, `image`) отвечают из его модели —
с секцией `[Interface]` файла (она истина, модель ведёт пиры); `conf_peers` и `allowed`
читают файл — по ним вызывающий видит ручную правку пиров. Состояние ядра (`names`, `show`,
`handshake`, `live_addrs`) конфига на диске не требует.
"""
from __future__ import annotations

import ipaddress
import json
import re
import time
from typing import Any, Callable, Final

from awgbot.core.iface import conf, life, store
from awgbot.core.iface._res import PSK_NAME, WORDS
from awgbot.core.iface.access import READ_S, Confs
from awgbot.core.iface.edit import Edit
from awgbot.core.iface.model import (CONFS, IMAGE_PEERS, LINE_VALUE, LINKS, OPT_VALUE, OPTS, ConfChange, ConfHead,
                                     ConfPeer, ConfRev, ConfStage, Defined, Handshake, IfaceImage, IfacePeer, LinkAddrs,
                                     Opt, Params, Peer, PeerState)
from awgbot.core.job.model import JobId, Started
from awgbot.core.os import awgdump as dump
from awgbot.core.os.host import Host, read_failed, tail
from awgbot.core.os.jobs import Jobs
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, Addr4, IfAddr4, IfName, Net4, Port, WgKey, WgPriv

# адрес второй стороны пира: адрес IPv4 с портом или IPv6 в скобках с портом. Имя здесь не годится:
# ядро разрешило бы его само один раз — а операция для того и есть, чтобы ставить новый адрес за именем
_ENDPOINT: Final = re.compile(r"(?:(?P<v4>[0-9.]{7,15})|\[(?P<v6>[0-9A-Fa-f:.]{2,45})\]):(?P<port>[1-9][0-9]{0,4})")
_ANY: Final = frozenset(range(256))
_EINVAL: Final = OSError(22, "shape")


class Iface:
    def __init__(self, host: Host, awg_dir: str, *, models: store.Store | None, jobs: Jobs, scripts: str | None,
                 watch_dir: str | None = None, clock: Callable[[], float] = time.monotonic,
                 scale: float = 1.0) -> None:
        """`models` — модели интерфейсов сервера (`None` — шлюз или сборка для зоны); `jobs` и
        `scripts` (каталог скриптов поставки) нужны одной операции — `define`; `watch_dir` —
        настоящий путь каталога конфигов для наблюдения; `scale` — множитель своих ожиданий."""
        self._c: Final = Confs(host, awg_dir, models, watch_dir=watch_dir, clock=clock, scale=scale)
        self._edit: Final = Edit(self._c)
        self._life: Final = life.Life(host, awg_dir, jobs=jobs, scripts=scripts, accept=self._edit.adopt,
                                      scale=scale)

    # ── ядро ────────────────────────────────────────────────────────────────
    def names(self) -> tuple[IfName, ...]:
        done = self._c.host.run(["awg", "show", "interfaces"], timeout=READ_S)
        return tuple(IfName(n) for n in done.out.split() if SHAPES[IfName](n))

    def show(self, iface: IfName) -> tuple[PeerState, ...]:
        # Состояние ядра, конфиг на диске не нужен (линк к резерву и интерфейсы, поднятые
        # скриптами, держат конфиг не здесь). Слова `all` и `interfaces` по форме — имена, а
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
            raise ApiError("failed", {"why": "exit", "program": "awg", "code": done.code,
                                      "detail": tail(done.err or done.out)})
        best = 0
        for line in done.out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                best = max(best, int(parts[1]))
        return Handshake(True, best or None)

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
        pub = self._c.secret(["awg", "pubkey"], READ_S, (priv + "\n").encode()).out.strip()
        if not conf.is_key(pub):
            raise ApiError("failed", {"why": "output", "program": "awg"})
        if any(len(o.value) > OPT_VALUE for o in opts):
            # обрезанный параметр дал бы конфиг устройства, который молча не подключается
            raise ApiError("limit", {"why": "opt_value", "max": OPT_VALUE})
        return Params(WgKey(pub), Port(port) if port is not None else None, opts)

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
            model = self._c.model(name)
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

    def image(self, iface: IfName) -> IfaceImage:
        model = self._c.model(iface)
        if model is None:
            raise invalid("iface", "unknown")
        first = ipaddress.IPv4Interface(model.addrs[0].split("#", 1)[0].split(",")[0].strip())
        if model.port is None:
            raise read_failed(self._c.path(iface), _EINVAL)        # интерфейс сервера без порта клоном не поднять
        opts = tuple(Opt(o.key, o.value) for o in model.opts if not o.commented)
        if len(opts) > OPTS or any(len(o.value) > OPT_VALUE for o in opts):
            raise ApiError("limit", {"why": "opt_value", "max": OPT_VALUE if len(opts) <= OPTS else OPTS})
        if len(model.peers) > IMAGE_PEERS:
            raise ApiError("limit", {"why": "peers", "max": IMAGE_PEERS})
        return IfaceImage(name=iface, addr=IfAddr4(str(first)), port=Port(model.port), priv=WgPriv(model.priv),
                          mtu=model.mtu, opts=opts,
                          peers=tuple(IfacePeer(WgKey(p.pub), WgPriv(p.psk) if p.psk else None, Addr4(p.ip))
                                      for p in model.peers))

    def conf_wait(self, iface: IfName, seen: ConfRev | None, seconds: int) -> ConfChange:
        if iface in WORDS or not self._c.known(iface):
            raise invalid("iface", "unknown")
        return self._c.revs.wait(iface, seen, float(seconds))

    # ── правка ──────────────────────────────────────────────────────────────
    def addr_put(self, iface: IfName, cidr: IfAddr4) -> bool:
        return self._edit.addr_put(iface, cidr)

    def addr_del(self, iface: IfName, cidr: IfAddr4) -> bool:
        return self._edit.addr_del(iface, cidr)

    def peer_put(self, iface: IfName, peer: Peer) -> bool:
        return self._edit.peer_put(iface, peer)

    def rebuild(self, iface: IfName, back: tuple[Peer, ...]) -> bool:
        return self._edit.rebuild(iface, back)

    def peer_del(self, iface: IfName, pub: WgKey) -> bool:
        return self._edit.peer_del(iface, pub)

    def peer_allowed_live(self, iface: IfName, pub: WgKey, allowed: tuple[Net4, ...]) -> None:
        if not self._c.host.exists(self._c.path(iface)):
            raise invalid("iface", "unknown")
        self._c.secret(["awg", "set", iface, "peer", pub, "allowed-ips", ",".join(allowed)], READ_S)   # пусто — снять все

    def peer_endpoint_live(self, iface: IfName, pub: WgKey, endpoint: str) -> None:
        if not _endpoint_ok(endpoint):
            raise invalid("endpoint", "shape")
        if not self._c.host.exists(self._c.path(iface)):
            raise invalid("iface", "unknown")
        self._c.secret(["awg", "set", iface, "peer", pub, "endpoint", endpoint], READ_S)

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
