"""state.py — чтения зоны: что хост ей даёт, состояние, записанное её скриптом, зона со слов
ядра и systemd, размеры и файлы гостя.

Состояние зоны (`state.json`) пишет только скрипт зоны — в каталог службы хоста; здесь оно
читается файлом, без программ и без следования ссылкам, только обычным файлом: его читают
сверка файервола и такты резерва, и «не прочитано» у них — не «зоны нет». Значения в файле — строки скрипта: элемент не по форме пропускается (в таблицы и
команды идут только адреса, подсети и имена), неизвестная фаза — `idle`.

Хранилище и диск гостя — каталоги его пользователя: служба хоста читает оттуда только
данные — без следования ссылкам, обычным файлом и в пределе, а размеры — занятым местом,
а не длиной (разреженный файл любой «длины» весит столько, сколько записано): по ним root
ставит потолки памяти юнитам. Файл гостя агенту (`guest_get`) в память не читается:
копируется потоком в безымянный файл каталога состояния службы хоста (на диске, 0600) с
пределом по ходу копирования; разреженный файл (длина больше занятого места) не
копируется вовсе — его «длину» гость задаёт без единого записанного байта.
"""
from __future__ import annotations

import errno
import ipaddress
import json
import os
import re
import struct
import tempfile
from typing import IO, Any, Final, Mapping

from awgbot.core.fw.model import Phase
from awgbot.core.os.host import Host, copy_fd, read_failed, tail
from awgbot.core.zone._res import (DB_FILE, GUEST_UNIT, NETNS_DIR, REP_FILE, RUN_DIR, SCRIPT, STATE_FILE, TG_VETH,
                                   VAR_DIR, WEBHOOK_FILE)
from awgbot.core.zone.model import (ADDRS, DB_SIZE_CEIL, EXTRAS, Cake, GuestRead, GuestSizes, Netmap, NetmapWhy, Plan,
                                    Relay, StoreKind, ZoneLive, ZoneNets, ZoneState)
from awgbot.core.zone.script import ZoneScript
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import (SHAPES, Addr4, Bytes, Fd, IfAddr4, IfName, Moment, Net4, Port)

READ_S: Final = 30.0                     # `--plan`: класс «применение»
SHOW_S: Final = 4.0                      # программы чтения класса «чтение»
STATE_MAX: Final = 64 * 1024             # байт состояния зоны
WEBHOOK_MAX: Final = 64 * 1024           # байт файла вебхука гостя
# на сколько длина файла гостя вправе превышать занятое им место: мелкие файлы файловая система
# хранит без своих блоков, хвост последнего блока не в счёт; разреженный «снимок» — гигабайты разницы
SPARSE_SLACK: Final = 1 << 20
# снимок реплики: открытый заголовок — метка, формат, размер базы (его пишет часть резерва агента)
SNAP_MAGIC: Final = b"AWGS"
SNAP_FORMAT: Final = 2
SNAP_HEAD: Final = 4 + 1 + 8
_PHASES: Final[Mapping[str, Phase]] = {"idle": "idle", "taking": "taking", "serving": "serving", "relay": "relay"}
_CAKES: Final[Mapping[str, Cake]] = {"absent": "absent", "kept": "kept", "on": "on", "off": "off"}
_STORES: Final[Mapping[str, StoreKind]] = {"tmpfs-noswap": "tmpfs-noswap", "ramfs": "ramfs"}
# причина маскарада вместо блоков — слово скрипта в файле состояния; иное слово — без причины
_NETMAP_WHY: Final[Mapping[str, NetmapWhy]] = {"kernel": "kernel", "pool": "pool", "bad_pool": "bad_pool"}
_YES: Final = {"yes": True, "no": False}
_PLAN_KEYS: Final = frozenset({"store", "cake", "netns", "awg", "webhook_port", "zone", "dnsmasq", "conntrack",
                               "python"})
_RELAY: Final = re.compile(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}:[1-9][0-9]{0,4}")
GUEST_READS: Final[dict[str, tuple[str, int]]] = {REP_FILE: (VAR_DIR, DB_SIZE_CEIL), WEBHOOK_FILE: (RUN_DIR, WEBHOOK_MAX)}


def _net(v: str) -> Net4 | None:
    try:
        return Net4(str(ipaddress.IPv4Network(v, strict=False))) if "/" in v else None
    except ValueError:
        return None


def _port(v: str) -> Port | None:
    return Port(int(v)) if v.isascii() and v.isdigit() and len(v) <= 5 and 1 <= int(v) <= 65535 else None


def _name(v: str) -> IfName | None:
    return IfName(v) if SHAPES[IfName](v) and v not in ("all", "interfaces") else None


def _moment(v: str) -> Moment | None:
    return Moment(v) if SHAPES[Moment](v) else None


def zone_state(raw: dict[str, Any]) -> ZoneState:
    """Состояние зоны по словарю файла. Старое состояние знало один клон (`iface`, `port`)."""
    def s(key: str) -> str:
        v = raw.get(key)
        return v.strip() if isinstance(v, str) else ""

    phase_raw = s("phase")
    phase: Phase = _PHASES.get(phase_raw, "idle") if phase_raw else ""
    iface = _name(s("iface"))
    ifaces = tuple(n for n in (_name(x) for x in s("ifaces").split()) if n)[:EXTRAS + 1] or ((iface,) if iface else ())
    ports = tuple(p for p in (_port(x) for x in s("ports").split()) if p)[:EXTRAS + 1]
    first = _port(s("port"))
    netmap: list[Netmap] = []
    for pair in s("netmap").split():
        net, _, block = pair.partition("=")
        a, b = _net(net), _net(block)
        if a and b and len(netmap) < EXTRAS + 1:
            netmap.append(Netmap(a, b))
    probe = s("probe_addr")
    probe = probe if not probe or "/" in probe else f"{probe}/32"     # скрипт принимает и адрес без длины
    probe_addr = IfAddr4(probe) if probe and SHAPES[IfAddr4](probe) else None
    relay = s("relay_to")
    return ZoneState(
        phase=phase, zone=s("zone") == "present", iface=iface, ifaces=ifaces,
        ports=ports or ((first,) if first else ()),
        zone_cidr=_net(s("zone_cidr")), zone_rf_cidr=_net(s("zone_rf_cidr")), zone_tg_cidr=_net(s("zone_tg_cidr")),
        tg=s("tg") == "up", netmap=tuple(netmap),
        netmap_why=_NETMAP_WHY.get(s("netmap_why"), ""),
        netmap_miss=tuple(n for n in (_name(x) for x in s("netmap_miss").split()) if n)[:EXTRAS + 1],
        admin=tuple(Addr4(a) for a in s("admin").split() if SHAPES[Addr4](a))[:ADDRS],
        probe_addr=probe_addr, probe_net=_net(s("probe_net")), probe_port=_port(s("probe_port")),
        cake=_CAKES.get(s("cake"), ""),
        webhook_port=_port(s("webhook_port")),
        relay_to=Relay(relay) if _RELAY.fullmatch(relay) else None,
        taken_at=_moment(s("taken_at")), serving_at=_moment(s("serving_at")), relay_at=_moment(s("relay_at")),
        wiped_at=_moment(s("wiped_at")))


def snapshot_db_size(head: bytes) -> int:
    """Открытый размер базы снимка реплики; 0 — не снимок этого формата или размер не правдоподобен."""
    if len(head) < SNAP_HEAD or head[:4] != SNAP_MAGIC or head[4] != SNAP_FORMAT:
        return 0
    (n,) = struct.unpack(">Q", head[5:SNAP_HEAD])
    return int(n) if n <= DB_SIZE_CEIL else 0


class Reads:
    def __init__(self, host: Host, script: ZoneScript, *, zone: str, state_dir: str, spool: str | None = None) -> None:
        """`zone` — имя пространства зоны; `state_dir` — каталог состояния зоны (путь хоста);
        `spool` — настоящий путь каталога, где ложится копия файла гостя для агента (каталог
        состояния службы хоста; `None` — каталог временных файлов процесса)."""
        self._host: Final = host
        self._script: Final = script
        self._zone: Final = zone
        self._dir: Final = state_dir.rstrip("/")
        self._state: Final = f"{self._dir}/{STATE_FILE}"
        self._spool: Final = spool

    # ── что хост даёт зоне ───────────────────────────────────────────────────
    def plan(self, nets: ZoneNets) -> Plan:
        done = self._script.done("--plan", self._script.env(nets), READ_S)
        kv: dict[str, str] = {}
        for line in done.out.splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key in _PLAN_KEYS:
                kv[key] = value.strip()
        try:
            if done.code != 0 or set(kv) != _PLAN_KEYS or kv["zone"] not in ("present", "absent"):
                raise KeyError("plan")
            port = None if kv["webhook_port"] == "none" else _port(kv["webhook_port"])
            if port is None and kv["webhook_port"] != "none":
                raise KeyError("webhook_port")
            return Plan(store=_STORES[kv["store"]], cake=_YES[kv["cake"]], netns=_YES[kv["netns"]], awg=_YES[kv["awg"]],
                        webhook_port=port, zone=kv["zone"] == "present", dnsmasq=_YES[kv["dnsmasq"]],
                        conntrack=_YES[kv["conntrack"]], python=_YES[kv["python"]])
        except KeyError:
            raise ApiError("failed", {"why": "output", "program": SCRIPT, "code": done.code,
                                      "detail": tail(done.err or done.out)}) from None

    # ── состояние зоны ───────────────────────────────────────────────────────
    def raw(self) -> dict[str, Any] | None:
        """Словарь файла состояния; файла нет — `None`; есть, а не прочитан или не объект —
        `failed{why: read}`."""
        try:
            data = self._host.read_in(self._dir, STATE_FILE, limit=STATE_MAX)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(self._state, e) from None
        except ApiError as e:
            if e.name == "limit":
                raise read_failed(self._state, OSError(errno.EFBIG, os.strerror(errno.EFBIG))) from None
            raise
        try:
            got = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            got = None
        if not isinstance(got, dict):
            raise ApiError("failed", {"why": "read", "path": self._state, "detail": "format"})
        return got

    def state(self) -> ZoneState:
        got = self.raw()
        return zone_state(got if got is not None else {})

    def clones(self) -> frozenset[str]:
        """Клоны, поднятые в зоне, — со слов её состояния; файла нет или он не разобран — клонов нет."""
        try:
            return frozenset(self.state().ifaces)
        except ApiError:
            return frozenset()

    # ── зона со слов ядра и systemd ──────────────────────────────────────────
    def live(self, nets: ZoneNets) -> ZoneLive:
        del nets                                         # подсети зоны чтению ядра не нужны: имена — закрытые
        zone = self._host.exists(f"{NETNS_DIR}/{self._zone}")
        tg = zone and self._host.run(["ip", "-n", self._zone, "link", "show", "dev", TG_VETH], timeout=SHOW_S,
                                     ok=range(256)).code == 0
        return ZoneLive(zone=zone, tg=tg, store=self.store_mounted(), guest=self.guest_active(),
                        rep=self._host.regular(f"{VAR_DIR}/{REP_FILE}"))

    def store_mounted(self) -> bool:
        """Хранилище гостя смонтировано: у каталога своё устройство, не то, что у каталога над ним."""
        here, above = self._host.space(RUN_DIR), self._host.space(os.path.dirname(RUN_DIR))
        return here is not None and above is not None and here.dev != above.dev

    def guest_active(self) -> bool:
        try:
            return self._host.run(["systemctl", "is-active", "--quiet", GUEST_UNIT], timeout=SHOW_S,
                                  ok=range(256)).code == 0
        except ApiError:
            return False

    # ── размеры и файлы гостя ────────────────────────────────────────────────
    def guest_sizes(self) -> GuestSizes:
        db_dir = f"{RUN_DIR}/{DB_FILE[0]}"
        db = self._used(db_dir, DB_FILE[1])
        rep = self._used(VAR_DIR, REP_FILE)
        rep_db = 0
        if rep:
            try:
                rep_db = snapshot_db_size(self._host.head_in(VAR_DIR, REP_FILE, SNAP_HEAD))
            except FileNotFoundError:
                rep = 0
            except OSError as e:
                raise read_failed(f"{VAR_DIR}/{REP_FILE}", e) from None
        # снимок не этого формата — ни места, ни базы: процесс открытия его и не прочтёт
        return GuestSizes(Bytes(db), Bytes(rep if rep_db else 0), Bytes(rep_db))

    def _used(self, folder: str, name: str) -> int:
        try:
            return self._host.used_in(folder, name, ceil=DB_SIZE_CEIL)
        except FileNotFoundError:
            return 0
        except OSError as e:
            raise read_failed(f"{folder}/{name}", e) from None

    def guest_get(self, name: GuestRead) -> Fd:
        spec = GUEST_READS.get(name)
        if spec is None:
            raise invalid("name", "enum")
        folder, limit = spec
        try:
            src = self._host.open_in(folder, name)
        except FileNotFoundError:
            raise invalid("name", "unknown") from None
        except OSError as e:
            raise read_failed(f"{folder}/{name}", e) from None
        try:
            st = os.fstat(src)
            if st.st_size > limit or st.st_size > st.st_blocks * 512 + SPARSE_SLACK:
                raise ApiError("limit", {"why": "file", "max": limit})
            try:
                with tempfile.TemporaryFile(dir=self._spool) as tmp:
                    # файл растёт, пока копируется, — предел по ходу копирования
                    copy_fd(src, lambda chunk: _put(tmp, chunk), limit)
                    tmp.flush()
                    tmp.seek(0)
                    return Fd(os.dup(tmp.fileno()))
            except OSError as e:
                raise read_failed(f"{folder}/{name}", e) from None
        finally:
            os.close(src)


def _put(out: IO[bytes], chunk: bytes) -> None:
    out.write(chunk)
