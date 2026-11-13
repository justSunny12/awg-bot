"""ops.py — исполнение команд модуля iface на хосте.

Конфиг интерфейса — файл `<каталог AWG>/<интерфейс>.conf`. Его закрытый ключ
за пределы core не выходит: наружу — открытый, выведенный из него; программам
он идёт вводом, а не файлом и не аргументом; вывод программы в отказе —
без ключей.

Правка пиров: новый текст пишется подменой файла (прежний — рядом, `.bak`), и
ядро приводится к нему без перезапуска интерфейса — живые соединения не
рвутся. Ядро не приняло — прежний текст на месте и в ядре, отказ.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import threading
from typing import Any, Final

from awgbot.common import timeouts
from awgbot.core.iface import conf, life, opentext
from awgbot.core.iface.model import (CONFS, LINKS, OPEN_TEXT, OPT_VALUE, POSTUP_MARKERS, PSK_TEXT, ConfHead, ConfPeer,
                                     ConfStage, Handshake, LinkAddrs, Opt, Params, Peer, PeerState)
from awgbot.core.job.model import Started
from awgbot.core.os import awgdump as dump
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, errno_word, tail
from awgbot.core.os.jobs import Jobs
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, IfAddr4, IfName, Net4, Port, WgKey

log = logging.getLogger("awgbot.core")

# адрес второй стороны пира: IPv4 или имя с портом, IPv6 в скобках с портом
_ENDPOINT: Final = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9.-]{0,62}|\[[0-9A-Fa-f:.]{2,45}\]):[1-9][0-9]{0,4}")

# программе — меньше, чем классу операции: отказ программы должен успеть уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0
# правка пира в худшем случае — четыре запуска: разбор и приведение ядра, затем то же при откате; вместе они
# обязаны быть заметно короче класса «применение», иначе отказ не успеет уйти ответом
STRIP_S: Final = READ_S
SYNC_S: Final = timeouts.LOCAL_APPLY / 5
QUICK_S: Final = timeouts.LOCAL_SCRIPT / 2 - 5.0  # вниз и вверх — в класс «скрипт»
LOCK_WAIT_S: Final = 15.0                         # правка пира ждёт замок интерфейса столько: ей самой — до 40 с (с откатом)
RESTART_WAIT_S: Final = 5.0                       # перезапуск: вниз и вверх занимают класс «скрипт» почти целиком
AWG_DIR: Final = "/etc/amnezia/amneziawg"
PSK_NAME: Final = "wireguard_psk.key"            # общий ключ сервера в каталоге AWG (кладёт `awg-server-init.sh`)
_ANY: Final = frozenset(range(256))               # код возврата разбираем сами: вывод программы — с ключом


class Iface:
    def __init__(self, host: Host, awg_dir: str = AWG_DIR, *, jobs: Jobs | None = None,
                 scripts: str | None = None) -> None:
        """`jobs` и `scripts` (каталог скриптов поставки) нужны одной операции —
        `define`; без них она отказывает `unavailable`."""
        self._host: Final = host
        self._dir: Final = awg_dir.rstrip("/")
        self._life: Final = life.Life(host, self._dir, jobs=jobs, scripts=scripts)
        self._locks: dict[str, Gate] = {}
        self._guard: Final = threading.Lock()

    # ── чтение ───────────────────────────────────────────────────────────────
    def names(self) -> tuple[IfName, ...]:
        done = self._host.run(["awg", "show", "interfaces"], timeout=READ_S)
        return tuple(IfName(n) for n in done.out.split() if SHAPES[IfName](n))

    def show(self, iface: IfName) -> tuple[PeerState, ...]:
        # Состояние ядра, конфиг на диске не нужен (линк к резерву и интерфейсы, поднятые
        # скриптами, держат конфиг не здесь). Слова `all` и `interfaces` по форме — имена, а
        # программе они значат «все интерфейсы хоста» с их закрытыми ключами — не имена.
        if iface in ("all", "interfaces"):
            raise invalid("iface", "unknown")
        # вывод начинается с закрытого ключа интерфейса и несёт общие ключи пиров — в отказ не идёт
        return dump.parse(self._secret(["awg", "show", iface, "dump"], READ_S).out)

    def handshake(self, iface: IfName) -> Handshake:
        if iface in ("all", "interfaces"):             # программе это «все интерфейсы хоста», а не имя
            raise invalid("iface", "unknown")
        done = self._host.run(["awg", "show", iface, "latest-handshakes"], timeout=READ_S, ok=_ANY)
        if done.code != 0:
            if self._host.run(["ip", "link", "show", "dev", iface], timeout=READ_S, ok=_ANY).code != 0:
                return Handshake(False, None)
            raise ApiError("failed", {"cmd": "awg", "code": done.code, "tail": tail(done.err or done.out)})
        best = 0
        for line in done.out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                best = max(best, int(parts[1]))
        return Handshake(True, best or None)

    def params(self, iface: IfName) -> Params:
        text = self._read(iface)
        private = conf.param(text, "PrivateKey", commented=False)
        if not private:
            raise ApiError("failed", {"why": "no_private_key"})
        pub = self._secret(["awg", "pubkey"], READ_S, (private + "\n").encode()).out.strip()
        if not conf.is_key(pub):
            raise ApiError("failed", {"cmd": "awg", "why": "output"})
        port = conf.param(text, "ListenPort", commented=False)
        opts = tuple(Opt(key, value) for key in conf.OBF_KEYS if (value := conf.param(text, key)) is not None)
        if any(len(o.value) > OPT_VALUE for o in opts):
            # обрезанный параметр дал бы конфиг устройства, который молча не подключается
            raise ApiError("limit", {"why": "opt_value", "max": OPT_VALUE})
        return Params(WgKey(pub), Port(int(port)) if port and port.isdigit() and 0 < int(port) < 65536 else None, opts)

    def conf_peers(self, iface: IfName) -> tuple[ConfPeer, ...]:
        return conf.peers_of(conf.split(self._read(iface))[1])

    def allowed(self, iface: IfName) -> tuple[str, ...]:
        return conf.allowed_lines(conf.split(self._read(iface))[1])

    def addrs(self, iface: IfName) -> tuple[str, ...]:
        return conf.addr_lines(self._read(iface))

    # ── открытое конфигов (`opentext.py`) ────────────────────────────────────
    def heads(self) -> tuple[ConfHead, ...]:
        out: list[ConfHead] = []
        for entry in self._host.names(self._dir):
            name = entry.removesuffix(".conf")
            if name == entry or not SHAPES[IfName](name):
                continue                                         # не конфиг интерфейса: имя не по форме
            try:
                raw = self._host.read(f"{self._dir}/{entry}")
            except (FileNotFoundError, IsADirectoryError):
                continue                                         # убран между перечнем и чтением; каталог с таким именем
            except OSError as e:
                raise ApiError("failed", {"why": "read", "iface": name, "os": errno_word(e)}) from None
            if len(out) == CONFS:
                raise ApiError("limit", {"why": "confs", "max": CONFS})
            out.append(opentext.head_of(IfName(name), raw.decode("utf-8", "surrogateescape")))
        return tuple(out)

    def open_text(self, iface: IfName, stage: ConfStage) -> str:
        if stage not in ("live", "next"):
            raise invalid("stage", "unknown")
        path = self._path(iface) + (".next" if stage == "next" else "")
        text = opentext.blank(self._file(path, "iface").decode("utf-8", "surrogateescape"))
        if len(text) > OPEN_TEXT:
            raise ApiError("limit", {"why": "text", "max": OPEN_TEXT})
        return text

    def psk(self) -> str:
        text = self._file(f"{self._dir}/{PSK_NAME}", "psk").decode("utf-8", "surrogateescape").strip()
        if len(text) > PSK_TEXT:
            raise ApiError("limit", {"why": "text", "max": PSK_TEXT})
        return text

    def _file(self, path: str, what: str) -> bytes:
        """Файл каталога AWG байтами: нет — `invalid{why: unknown}`, не прочитан —
        `failed{why: read, os}` (слово errno: путь в отказ не идёт)."""
        try:
            return self._host.read(path)
        except FileNotFoundError:
            raise invalid(what, "unknown") from None
        except OSError as e:
            raise ApiError("failed", {"why": "read", "os": errno_word(e)}) from None

    # ── второй адрес ─────────────────────────────────────────────────────────
    def live_addrs(self, iface: IfName) -> tuple[IfAddr4, ...]:
        done = self._host.run(["ip", "-j", "-4", "addr", "show", "dev", iface], timeout=READ_S, ok=_ANY)
        if done.code != 0:
            return ()
        return tuple(a for link in _links(done.out) for a in link.addrs)

    def addrs_all(self) -> tuple[LinkAddrs, ...]:
        done = self._host.run(["ip", "-j", "-4", "addr", "show"], timeout=READ_S)
        return _links(done.out)[:LINKS]

    def addr_put(self, iface: IfName, cidr: IfAddr4) -> bool:
        with self._lock(iface):
            text = self._read(iface)
            new, added = conf.with_addr(text, cidr)
            if added:
                self._rewrite(iface, text, new)
        # адрес на живой интерфейс — и когда строка уже была: интерфейс могли поднять до неё
        self._live(["ip", "addr", "replace", cidr, "dev", iface])
        return added

    def addr_del(self, iface: IfName, cidr: IfAddr4) -> bool:
        with self._lock(iface):
            text = self._read(iface)
            new, dropped = conf.without_addr(text, cidr)
            if dropped:
                self._rewrite(iface, text, new)
        self._live(["ip", "addr", "del", cidr, "dev", iface])
        return dropped

    def _live(self, argv: list[str]) -> None:
        """Адрес на живом интерфейсе — как получится: конфиг уже таков, каким его
        просили, а интерфейс может быть опущен или адрес уже снят. Отказ здесь
        отказом операции не становится (иначе файл изменён, а ответ — «не вышло»,
        и повтор упирается в то же) — строка в журнал."""
        try:
            done = self._host.run(argv, timeout=READ_S, ok=_ANY)
        except ApiError as e:
            log.warning("интерфейс: %s не выполнена (%s %r)", " ".join(argv[:3]), e.name, e.data)
            return
        if done.code != 0:
            log.info("интерфейс: %s — код %d", " ".join(argv[:3]), done.code)

    # ── правка пиров ─────────────────────────────────────────────────────────
    def peer_put(self, iface: IfName, peer: Peer) -> bool:
        with self._lock(iface):
            text = self._read(iface)
            # Пиру — ровно один адрес из сетей самого интерфейса. Шире (подсеть, весь интернет)
            # или чужое — и пир забрал бы на себя трафик других устройств; решает это core, а
            # не тот, кто просит: просящий может ошибиться или быть не тем, за кого себя выдаёт.
            nets = conf.addr_nets(text)
            if len(peer.ips) != 1:
                raise invalid("peer", "ips")
            want = ipaddress.IPv4Network(peer.ips[0])
            if want.prefixlen != 32 or not any(want.subnet_of(net) for net in nets):
                raise invalid("peer", "ips")
            header, blocks = conf.split(text)
            if any(b.pub == peer.pub for b in blocks):
                self._settle(iface, peer.pub, want=True)
                return False
            self._swap(iface, text, conf.build(header, [*blocks, conf.block_of(peer)]))
            return True

    def peer_allowed_live(self, iface: IfName, pub: WgKey, allowed: tuple[Net4, ...]) -> None:
        if not self._host.exists(self._path(iface)):
            raise invalid("iface", "unknown")
        self._secret(["awg", "set", iface, "peer", pub, "allowed-ips", ",".join(allowed)], READ_S)   # пусто — снять все

    def peer_endpoint_live(self, iface: IfName, pub: WgKey, endpoint: str) -> None:
        if _ENDPOINT.fullmatch(endpoint) is None or int(endpoint.rsplit(":", 1)[1]) > 65535:
            raise invalid("endpoint", "shape")
        if not self._host.exists(self._path(iface)):
            raise invalid("iface", "unknown")
        self._secret(["awg", "set", iface, "peer", pub, "endpoint", endpoint], READ_S)

    def peer_del(self, iface: IfName, pub: WgKey) -> bool:
        with self._lock(iface):
            text = self._read(iface)
            header, blocks = conf.split(text)
            kept = [b for b in blocks if b.pub != pub]
            if len(kept) == len(blocks):
                self._settle(iface, pub, want=False)
                return False
            self._swap(iface, text, conf.build(header, kept))
            return True

    def restart(self, iface: IfName) -> None:
        with self._lock(iface).within(RESTART_WAIT_S):
            path = self._path(iface)
            self._read(iface)                                    # конфига нет — отказ раньше, чем интерфейс уйдёт вниз
            # вниз может честно не сработать (интерфейса нет) — это не повод не поднимать его
            self._host.run(["awg-quick", "down", path], timeout=QUICK_S, ok=_ANY)
            self._secret(["awg-quick", "up", path], QUICK_S)

    def postup_drop(self, iface: IfName, marker: str) -> bool:
        if marker not in POSTUP_MARKERS:
            raise invalid("marker", "unknown")
        # под замком интерфейса, как правка пиров: файл один, и пир, записанный между чтением
        # и записью, иначе был бы затёрт прочитанным раньше текстом
        with self._lock(iface):
            text = self._read(iface)
            new, dropped = conf.without_postup(text, marker)
            if dropped:
                self._rewrite(iface, text, new)
                log.info("интерфейс %s: строки PostUp прежней обвязки (%s) сняты из конфига", iface, marker)
            return dropped

    # ── рождение и уход интерфейса сервера (`life.py`) ───────────────────────
    def define(self, iface: IfName, subnet_prefix: str, listen_port: Port | None) -> Started:
        return self._life.define(iface, subnet_prefix, listen_port)

    def retire(self, iface: IfName) -> bool:
        life.server_name(iface)                                  # до замка: имя линка замок не заводит
        return self._life.retire(iface, self._lock(iface))

    # ── хост ─────────────────────────────────────────────────────────────────
    def _lock(self, iface: str) -> Gate:
        """Замок интерфейса. Заводится только для интерфейса, чей конфиг есть:
        иначе команды с выдуманными именами копили бы замки без предела."""
        with self._guard:
            held = self._locks.get(iface)
            if held is None:
                if not self._host.exists(self._path(iface)):
                    raise invalid("iface", "unknown")
                held = self._locks[iface] = Gate("iface", LOCK_WAIT_S)
            return held

    def _path(self, iface: str) -> str:
        return f"{self._dir}/{iface}.conf"

    def _read(self, iface: str) -> str:
        try:
            return self._host.read(self._path(iface)).decode("utf-8", "surrogateescape")
        except FileNotFoundError:
            raise invalid("iface", "unknown") from None
        except OSError:
            raise ApiError("failed", {"why": "read"}) from None

    def _rewrite(self, iface: str, old: str, new: str) -> bytes:
        """Новый текст — в файл, прежний — рядом. Возвращает прежний байтами."""
        path = self._path(iface)
        before = old.encode("utf-8", "surrogateescape")
        self._host.write(path + ".bak", before, mode=0o600)
        self._host.write(path, new.encode("utf-8", "surrogateescape"), mode=0o600)
        return before

    def _swap(self, iface: str, old: str, new: str) -> None:
        """Новый текст — в файл и в ядро; ядро отказало — прежний на месте."""
        path = self._path(iface)
        before = self._rewrite(iface, old, new)
        try:
            self._sync(iface, path)
        except ApiError:
            self._host.write(path, before, mode=0o600)
            try:
                self._sync(iface, path)                          # ядро — к прежнему конфигу
            except ApiError as again:
                log.error("интерфейс %s: прежний конфиг возвращён в файл, но не в ядро (%s %r)",
                          iface, again.name, again.data)
            raise

    def _settle(self, iface: str, pub: str, *, want: bool) -> None:
        """Путь «без изменений»: файл уже такой, но прошлую правку мог оборвать
        перезапуск core между записью файла и `syncconf` — тогда пир в ядре
        остался (отозванное устройство с доступом) или не появился, а повтор
        ответил бы «не было» / «уже есть». Ядро расходится с файлом по этому
        пиру — привести (отказ — отказ операции: повтор обязан сойтись)."""
        done = self._host.run(["awg", "show", iface, "peers"], timeout=READ_S, ok=_ANY)
        if done.code != 0:
            return                                               # интерфейс не поднят: сверять не с чем
        if (pub in done.out.split()) != want:
            log.warning("интерфейс %s: пир в ядре расходится с конфигом (оборванная правка) — привожу", iface)
            self._sync(iface, self._path(iface))

    def _sync(self, iface: str, path: str) -> None:
        """Ядро — к конфигу, без перезапуска интерфейса. Разобранный конфиг (с
        закрытым ключом) идёт следующей программе вводом, диска не касается."""
        bare = self._secret(["awg-quick", "strip", path], STRIP_S)
        self._secret(["awg", "syncconf", iface, "/dev/stdin"], SYNC_S, bare.out.encode("utf-8", "surrogateescape"))

    def _secret(self, argv: list[str], timeout: float, stdin: bytes | None = None) -> Done:
        """Запуск программы, которая работает с ключами: в отказ идёт только её
        вывод ошибок, и тот — без ключей (строку, которую программа не разобрала
        и напечатала, она могла взять из конфига). Ключи вычищаются из вывода
        целиком, до обрезки хвоста."""
        try:
            done = self._host.run(argv, timeout=timeout, stdin=stdin, ok=_ANY)
        except ApiError as e:
            if "tail" not in e.data:
                raise
            # хвост собрал сам хост (программа не уложилась в срок): в нём может быть её обычный вывод, и
            # обрезан он где придётся — хоть посреди ключа, а кусок ключа уже не узнать. Отказ — без хвоста
            raise ApiError(e.name, {k: v for k, v in e.data.items() if k != "tail"}) from None
        if done.code != 0:
            raise ApiError("failed", {"cmd": argv[0], "code": done.code, "tail": tail(conf.scrub(done.err))})
        return done


def _links(text: str) -> tuple[LinkAddrs, ...]:
    """Интерфейсы с адресами IPv4 из `ip -j -4 addr show`: имя не по форме —
    интерфейс пропущен, адрес не по форме — пропущен адрес."""
    try:
        got: Any = json.loads(text or "[]")
    except ValueError:
        raise ApiError("failed", {"cmd": "ip", "why": "output"}) from None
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
