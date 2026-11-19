"""Подставная сеть DNS для `dnsauth.Names`, подставной шов HTTP провайдеров и маршруты провайдеров стенда записи
(`_make.py`); данные-заглушки — документационные адреса и секреты словом DUMMY."""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Any, Callable

from awgbot.agent.reserve.record.model import DnsApiError
from awgbot.common import dnsauth
from tests5.kit import FakeClock

# ── данные-заглушки: адреса — документационные сети, секреты — словом DUMMY ──
NAME = "vpn.example.org"
DEEP = "a.vpn.example.org"                  # имя глубже зоны: поиск зоны Cloudflare идёт дольше
OWN = "203.0.113.5"                         # свой адрес (резолв своего имени)
NEW = "203.0.113.6"                         # свой новый адрес (сервер переехал на другой адрес)
PEER = "203.0.113.8"                        # адрес второго сервера
FOREIGN = "203.0.113.77"                    # чужой адрес
PEER_HOST = "beta.example.org"
TOKEN = "DUMMY-token-7f3a9c"
DYN_PASS = "DUMMY-pass-4b21"
DYN_USER = "login"
DYN_URL = f"https://{DYN_USER}:{DYN_PASS}@dyn.example.org:8443/nic/update"
DYN_SERVER = "https://dyn.example.org:8443"
DUCK_NAME = "myvpn.duckdns.org"
DP_NAME = "vpn.example.dpdns.org"
SYSTEM_RESOLVER = "192.0.2.53"
NS_ADDR = "198.51.100.53"


# ── подставная сеть DNS для `dnsauth.Names` ──────────────────────────────────
def _label(text: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in text.strip(".").split(".")) + b"\x00"


def _reply(qid: int, name: str, qtype: int, records: list[tuple[str, int, int, bytes]], rcode: int = 0) -> bytes:
    head = struct.pack(">HHHHHH", qid, 0x8180 | rcode, 1, len(records), 0, 0)
    body = _label(name) + struct.pack(">HH", qtype, 1)
    for rname, rtype, ttl, rdata in records:
        body += _label(rname) + struct.pack(">HHIH", rtype, 1, ttl, len(rdata)) + rdata
    return head + body


class DnsNet:
    """Сеть DNS по форме `dnsauth.Net`: системный резолвер знает серверы имён зон `zones` (один сервер имён на
    `NS_ADDR`), сервер имён отвечает записями A из `a` (имя → [(адрес, TTL)]). `silent` — сервер имён молчит;
    `cname` — имена-псевдонимы без A. Запросы A к серверу имён — `a_reads`."""

    def __init__(self) -> None:
        self.zones = {"example.org", "duckdns.org", "example.dpdns.org"}
        self.a: dict[str, list[tuple[str, int]]] = {NAME: [(OWN, 60)]}
        self.silent = False
        self.cname: set[str] = set()
        self.no_resolvers = False
        self.asked: list[tuple[str, str, int]] = []

    @property
    def a_reads(self) -> int:
        return sum(1 for server, _n, t in self.asked if server == NS_ADDR and t == 1)

    def ask(self, server: str, packet: bytes, timeout: float) -> bytes:
        name, off = dnsauth.read_name(packet, 12)
        qtype = struct.unpack(">H", packet[off:off + 2])[0]
        qid = struct.unpack(">H", packet[:2])[0]
        self.asked.append((server, name, qtype))
        if server == SYSTEM_RESOLVER and qtype == 2:
            if name in self.zones:
                return _reply(qid, name, 2, [(name, 2, 3600, _label("ns1.example.net"))])
            return _reply(qid, name, 2, [])
        if server == NS_ADDR and qtype == 1:
            if self.silent:
                raise OSError("DUMMY: timed out")
            if name in self.cname:
                return _reply(qid, name, 1, [(name, 5, 300, _label("edge.example.net"))])
            recs = [(name, 1, ttl, bytes(int(p) for p in ip.split("."))) for ip, ttl in self.a.get(name, [])]
            return _reply(qid, name, 1, recs, rcode=0 if recs else 3)
        raise OSError("DUMMY: no route")

    def lookup(self, name: str, timeout: float) -> list[str]:
        return [NS_ADDR] if name == "ns1.example.net" else []

    def resolvers(self) -> list[str]:
        return [] if self.no_resolvers else [SYSTEM_RESOLVER]


# ── подставной шов HTTP провайдеров ──────────────────────────────────────────
Resp = tuple[int, str] | BaseException | Callable[[str, bytes | None], "tuple[int, str]"]


@dataclass
class HttpCall:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None
    timeout: float
    auth: tuple[str, str] | None

    def json(self) -> Any:
        return json.loads(self.body or b"null")


class FakeHttp:
    """Шов `Http`: маршрут — (метод или `None` — любой кроме GET, подстрока адреса) → ответ; позже заданный маршрут
    главнее. Нет маршрута — (404, "{}"). `cost` — сколько секунд часов теста съедает запрос: число или «весь свой
    срок» (`"timeout"`)."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.routes: list[tuple[str | None, str, Resp]] = []
        self.calls: list[HttpCall] = []
        self.cost: float | str = 0.0

    def route(self, method: str | None, needle: str, resp: Resp) -> "FakeHttp":
        self.routes.insert(0, (method, needle, resp))
        return self

    def request(self, method: str, url: str, *, headers: Any, body: bytes | None, timeout: float,
                auth: tuple[str, str] | None = None) -> tuple[int, str]:
        self.calls.append(HttpCall(method, url, dict(headers or {}), body, float(timeout), auth))
        spend = float(timeout) if self.cost == "timeout" else float(self.cost)
        if spend > 0:
            self._clock.shift(seconds=spend)
        for m, needle, resp in self.routes:
            if needle in url and (m == method or (m is None and method != "GET")):
                if isinstance(resp, BaseException):
                    raise resp
                if callable(resp):
                    return resp(url, body)
                return resp
        return 404, "{}"

    def writes(self) -> list[HttpCall]:
        return [c for c in self.calls if c.method != "GET" or "/update" in c.url]


def silent() -> DnsApiError:
    """Ответа HTTP нет (сеть, TLS, таймаут) — так шов говорит по договору."""
    return DnsApiError("silent", "DUMMY: timed out")


def cf_routes(http: FakeHttp, name: str = NAME, *, content: str = OWN, ttl: int = 120) -> FakeHttp:
    """Cloudflare: зона ищется укорачиванием имени, запись A — по имени, правка — по номеру записи."""
    zone = "example.org"
    labels = name.split(".")
    for i in range(len(labels) - 2):
        http.route("GET", f"/zones?name={'.'.join(labels[i:])}", (200, json.dumps({"success": True, "result": []})))
    http.route("GET", f"/zones?name={zone}", (200, json.dumps({"success": True, "result": [{"id": "Z1"}]})))
    http.route("GET", "/user/tokens/verify", (200, json.dumps({"success": True, "result": {"status": "active"}})))
    http.route("GET", "/zones/Z1/dns_records", (200, json.dumps({"success": True, "result": [
        {"id": "R1", "type": "A", "name": name, "content": content, "ttl": ttl, "proxied": False}]})))
    http.route(None, "/zones/Z1/dns_records/R1", (200, json.dumps({"success": True, "result": {}})))
    return http


def cf_error(code: int, message: str) -> tuple[int, str]:
    return code, json.dumps({"success": False, "errors": [{"code": 10000, "message": message}]})


DP_A = {"id": "R7", "type": "A", "name": "vpn", "value": OWN, "ttl": 120, "protected": False, "etag": "W/\"e1\""}


def dp_records(*recs: dict[str, Any]) -> tuple[int, str]:
    return 200, json.dumps({"success": True, "data": list(recs)})


def dp_routes(http: FakeHttp) -> FakeHttp:
    """DigitalPlat: домен — самый длинный суффикс имени из перечня, запись — по имени внутри домена."""
    http.route("GET", "/domains", (200, json.dumps({"success": True, "data": [
        {"domain": "dpdns.org", "status": "active"}, {"domain": "example.dpdns.org", "status": "active"}]})))
    http.route("GET", "/domains/dpdns.org/dns/records", dp_records(
        {"id": "X1", "type": "A", "name": "vpn.example", "value": FOREIGN, "ttl": 60}))
    http.route("GET", "/domains/example.dpdns.org/dns/records", dp_records(DP_A))
    http.route(None, "/domains/example.dpdns.org/dns/records/R7",
               (202, json.dumps({"success": True, "data": {"operation_id": "op1"}})))
    return http


def dp_error(code: int, message: str) -> tuple[int, str]:
    return code, json.dumps({"success": False, "error": {"code": "DUMMY", "message": message}})


__all__ = ["DEEP", "DP_A", "DP_NAME", "DUCK_NAME", "DYN_PASS", "DYN_SERVER", "DYN_URL", "DYN_USER", "DnsNet",
           "FOREIGN", "FakeHttp", "HttpCall", "NAME", "NEW", "NS_ADDR", "OWN", "PEER", "PEER_HOST", "Resp",
           "SYSTEM_RESOLVER", "TOKEN", "cf_error", "cf_routes", "dp_error", "dp_records", "dp_routes", "silent"]
