"""dnsauth.py — запись A имени у авторитетного сервера зоны: факт без кэшей, общий серверу и шлюзу.

Системный резолвер отвечает из кэша, и после смены записи ещё долго называет прежний адрес; авторитетный сервер
зоны называет то, что записано сейчас, и срок жизни записи. Путь: серверы имён ближайшей зоны (спрашиваем системные
резолверы из `/etc/resolv.conf`, укорачивая имя) → их адреса (системным резолвером) → запрос A напрямую.

Техника без состояния и без слов для человека: отказ — `DnsFault` с кодом. Сеть — тремя швами (`Net`): один
UDP-запрос, разрешение имени системным резолвером с потолком ожидания, перечень системных резолверов; настоящие —
`SystemNet`. Весь поход укладывается в `budget_s` по монотонным часам (каждый запрос — не дольше `TIMEOUT`).
"""
from __future__ import annotations

import ipaddress
import random
import socket
import threading
import struct
import time
from dataclasses import dataclass
from typing import Any, Callable, Final, Literal, Protocol

TIMEOUT: Final = 3.0                     # с на один запрос и одно разрешение имени
BUDGET_S: Final = 10.0                   # с на весь поход к авторитетному серверу
RESOLVERS_MAX: Final = 3                 # системных резолверов из resolv.conf
NS_ADDRS: Final = 2                      # адресов одного сервера имён
REPLY_MAX: Final = 4096                  # байт ответа
RESOLV_CONF: Final = "/etc/resolv.conf"
_A: Final = 1
_NS: Final = 2
_CNAME: Final = 5

FaultCode = Literal[
    "name",          # имя не годится для DNS
    "no_resolver",   # системных резолверов нет
    "no_zone",       # серверы имён зоны не нашлись
    "silent",        # никто не ответил за срок
    "stranger",      # ответ не на наш запрос
    "rcode",         # сервер ответил кодом ошибки
    "cut",           # ответ оборван или искажён
    "cname",         # имя — псевдоним без записи A
]


class DnsFault(Exception):
    """Запись не прочитана: `code` — почему, `detail` — адрес сервера или код ответа (для журнала)."""

    def __init__(self, code: FaultCode, detail: str = "") -> None:
        super().__init__(code, detail)
        self.code: FaultCode = code
        self.detail = detail


@dataclass(frozen=True)
class Record:
    """Запись ответа: имя, тип, данные, срок жизни; `msg` и `at` — ответ целиком и место данных в нём (имена в
    данных сжаты указателями в ответ)."""
    name: str
    type: int
    rdata: bytes
    ttl: int
    msg: bytes
    at: int


class Net(Protocol):
    def ask(self, server: str, packet: bytes, timeout: float) -> bytes:
        """Один UDP-запрос серверу `server:53`; ответа нет — `OSError`."""
        ...

    def lookup(self, name: str, timeout: float) -> list[str]:
        """Адреса IPv4 имени системным резолвером; не разрешилось за срок — пусто."""
        ...

    def resolvers(self) -> list[str]:
        """Адреса системных резолверов; не узнать — пусто."""
        ...


class SystemNet:
    """Настоящая сеть: сокет UDP, `getaddrinfo` с потолком ожидания (своего срока у него нет — запрос идёт в
    отдельном потоке-демоне, просроченный бросается: простаивающий поток пула держал бы выход процесса), `/etc/resolv.conf`."""

    def ask(self, server: str, packet: bytes, timeout: float) -> bytes:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        try:
            s.sendto(packet, (server, 53))
            data, _ = s.recvfrom(REPLY_MAX)
            return data
        finally:
            s.close()

    def lookup(self, name: str, timeout: float) -> list[str]:
        box: dict[str, Any] = {}
        done = threading.Event()

        def ask() -> None:
            try:
                box["out"] = socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_DGRAM)
            except (OSError, UnicodeError):
                box["out"] = []
            except BaseException as e:                   # noqa: BLE001 — иной сбой отдаётся вызывающему как есть
                box["fault"] = e
            finally:
                done.set()

        threading.Thread(target=ask, name="awg-dnsauth", daemon=True).start()
        if not done.wait(timeout):
            return []
        if "fault" in box:
            raise box["fault"]
        infos = box["out"]
        if not infos:
            return []
        return sorted({str(i[4][0]) for i in infos})

    def resolvers(self) -> list[str]:
        try:
            with open(RESOLV_CONF, encoding="utf-8") as f:
                lines = [ln.split() for ln in f if ln.startswith("nameserver")]
        except OSError:
            return []
        return [parts[1] for parts in lines if len(parts) > 1][:RESOLVERS_MAX]


# ── пакет ────────────────────────────────────────────────────────────────────
def qname(name: str) -> bytes:
    """Имя запроса на проводе; не годится — `DnsFault("name")`."""
    bare = name.strip(".")
    if not bare or len(name) > 253:
        raise DnsFault("name")
    out = b""
    for label in bare.split("."):
        try:
            raw = label.encode("idna")
        except UnicodeError as e:
            raise DnsFault("name") from e
        if not raw or len(raw) > 63:
            raise DnsFault("name")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def read_name(msg: bytes, off: int) -> tuple[str, int]:
    """Имя из ответа с места `off` (со сжатием) и место после него; оборвано — `IndexError`."""
    labels: list[str] = []
    jumped, end = False, off
    for _ in range(128):
        ln = msg[off]
        if ln == 0:
            off += 1
            break
        if ln & 0xC0 == 0xC0:
            ptr = struct.unpack(">H", msg[off:off + 2])[0] & 0x3FFF
            if not jumped:
                end = off + 2
            off, jumped = ptr, True
            continue
        labels.append(msg[off + 1:off + 1 + ln].decode("ascii", errors="replace"))
        off += 1 + ln
    if not jumped:
        end = off
    return ".".join(labels), end


def _records(data: bytes, questions: int, n: int) -> list[Record]:
    off = 12
    for _ in range(questions):
        _, off = read_name(data, off)
        off += 4
    out: list[Record] = []
    for _ in range(n):
        name, off = read_name(data, off)
        rtype, _cls, ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
        off += 10
        if off + rdlen > len(data):
            raise IndexError("rdata")
        out.append(Record(name=name, type=int(rtype), rdata=data[off:off + rdlen], ttl=int(ttl), msg=data, at=off))
        off += rdlen
    return out


def query(net: Net, server: str, name: str, qtype: int, timeout: float = TIMEOUT,
          *, qid: int | None = None) -> list[Record]:
    """Один запрос: записи ответа и раздела authority. «Имени нет» (NXDOMAIN) — ответ без записей. Отказы —
    `DnsFault`: `silent`, `stranger`, `rcode`, `cut`."""
    n = random.randrange(65536) if qid is None else int(qid)
    packet = struct.pack(">HHHHHH", n, 0x0100, 1, 0, 0, 0) + qname(name) + struct.pack(">HH", qtype, 1)
    try:
        data = net.ask(server, packet, timeout)
    except OSError as e:
        raise DnsFault("silent", server) from e
    if len(data) < 12 or struct.unpack(">H", data[:2])[0] != n:
        raise DnsFault("stranger", server)
    _, flags, qd, an, ns, _ar = struct.unpack(">HHHHHH", data[:12])
    if flags & 0x000F not in (0, 3):
        raise DnsFault("rcode", f"{server}:{flags & 0xF}")
    try:
        return _records(data, qd, an + ns)
    except (IndexError, struct.error) as e:
        raise DnsFault("cut", server) from e


# ── поход ────────────────────────────────────────────────────────────────────
class _Budget:
    def __init__(self, seconds: float, monotonic: Callable[[], float]) -> None:
        self._monotonic = monotonic
        self._until = monotonic() + seconds

    def left(self, per_call: float) -> float:
        """Срок следующего запроса; общий срок вышел — `DnsFault("silent")`."""
        rest = self._until - self._monotonic()
        if rest <= 0:
            raise DnsFault("silent", "budget")
        return min(per_call, rest)


def _zone_servers(net: Net, name: str, timeout: float, budget: _Budget) -> list[str]:
    """Имена серверов имён ближайшей зоны: спрашиваем системные резолверы, укорачивая имя."""
    resolvers = net.resolvers()[:RESOLVERS_MAX]
    if not resolvers:
        raise DnsFault("no_resolver")
    labels = name.strip(".").split(".")
    for i in range(len(labels) - 1):
        zone = ".".join(labels[i:])
        for server in resolvers:
            try:
                recs = query(net, server, zone, _NS, budget.left(timeout))
            except DnsFault as e:
                if e.detail == "budget" or e.code == "name":
                    raise
                continue
            try:
                names = [read_name(r.msg, r.at)[0] for r in recs if r.type == _NS]
            except (IndexError, struct.error):
                continue
            if names:
                return names
            break                                         # резолвер ответил «у этого имени зоны нет» — имя короче
    raise DnsFault("no_zone")


def authoritative(net: Net, name: str, *, timeout: float = TIMEOUT, budget_s: float = BUDGET_S,
                  monotonic: Callable[[], float] = time.monotonic) -> tuple[tuple[str, ...], int]:
    """Адреса записи A имени у авторитетного сервера зоны (по возрастанию) и её срок жизни (наименьший из ответа;
    0 — записи нет). Имя — псевдоним без записи A — `DnsFault("cname")`: «записи нет» увело бы вызывающего по
    ложному следу. Никто не ответил — отказ последнего сервера."""
    qname(name)                                           # имя не по форме — отказ до сети
    budget = _Budget(budget_s, monotonic)
    last: DnsFault | None = None
    want = name.lower().rstrip(".")
    for ns in _zone_servers(net, name, timeout, budget):
        for addr in net.lookup(ns, budget.left(timeout))[:NS_ADDRS]:
            try:
                recs = query(net, addr, name, _A, budget.left(timeout))
            except DnsFault as e:
                if e.detail == "budget":
                    raise
                last = e
                continue
            found = [(r.rdata, r.ttl) for r in recs if r.type == _A and len(r.rdata) == 4]
            if not found and any(r.type == _CNAME and r.name.lower().rstrip(".") == want for r in recs):
                raise DnsFault("cname")
            addrs = tuple(sorted({str(ipaddress.IPv4Address(rdata)) for rdata, _ttl in found}))
            return addrs, (min(ttl for _rdata, ttl in found) if found else 0)
    raise last or DnsFault("silent")


def resolve4(net: Net, host: str, timeout: float = TIMEOUT) -> str:
    """Первый адрес IPv4 имени у системного резолвера (с его кэшем); не разрешилось за срок — пусто. Адрес вместо
    имени — он сам."""
    try:
        return str(ipaddress.IPv4Address(host.strip()))
    except ValueError:
        pass
    got = net.lookup(host, timeout)
    return got[0] if got else ""


class Names:
    """Имена глазами модуля: системный резолвер и запись у авторитетного сервера.

    Запись читается двумя способами. `read` отдаёт итог одним значением (адреса и TTL либо отказ `DnsFault`) и
    принимает срок вызова — его зовут из разных потоков одного объекта. `authoritative` — отказ `None`, причина — в
    поле `fault`, общем на объект: годится только вызывающему из одного потока."""

    def __init__(self, net: Net | None = None, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._net: Final[Net] = net if net is not None else SystemNet()
        self._monotonic: Final = monotonic
        self.fault: DnsFault | None = None

    def resolve4(self, host: str, timeout: float = TIMEOUT) -> str:
        return resolve4(self._net, host, timeout)

    def read(self, name: str, *, budget_s: float = BUDGET_S) -> tuple[tuple[str, ...], int]:
        """Адреса записи A у авторитетного сервера (по возрастанию) и наименьший TTL (пусто и 0 — записи нет); не
        прочитано — `DnsFault`. Весь поход — не дольше `budget_s`, но и не дольше `BUDGET_S`: вызывающий, у которого
        чтение — часть своего вызова со своим сроком, сужает поход, а растянуть его не может. Поле `fault` не
        трогает."""
        return authoritative(self._net, name, budget_s=min(float(budget_s), BUDGET_S), monotonic=self._monotonic)

    def authoritative(self, name: str) -> tuple[tuple[str, ...], int] | None:
        try:
            got = self.read(name)
        except DnsFault as e:
            self.fault = e
            return None
        self.fault = None
        return got


__all__ = ["BUDGET_S", "DnsFault", "FaultCode", "NS_ADDRS", "Names", "Net", "RESOLVERS_MAX", "Record", "SystemNet",
           "TIMEOUT", "authoritative", "qname", "query", "read_name", "resolve4"]
