"""Загрузка исходников AmneziaWG для `gw-kit` (`tools/gwkit_fetch.py`) над подставным соединением: сроки свои
(соединение и чтение), повтор только сбоя соединения, срока и 5xx, переадресации — на https и не без конца,
размер ограничен.

Цена ошибки: загрузка без своих сроков висит на сроках библиотеки; повтор отказа 404 — лишние запросы; переход
по переадресации на http — исходники ядра мимо TLS; бесконечная переадресация — команда не кончается.
"""
from __future__ import annotations

import socket
import ssl
import threading
import time

import pytest

from awgbot.common import net4
from tools import gwkit_fetch as net

pytestmark = pytest.mark.unit

URL = "https://github.com/amnezia-vpn/amneziawg-tools/archive/refs/tags/v3.1.1.tar.gz"


class Resp:
    def __init__(self, status: int, body: bytes = b"", location: str | None = None, *, stall: bool = False) -> None:
        self.status, self._body, self._loc, self._stall = status, body, location, stall

    def getheader(self, name: str) -> str | None:
        return self._loc if name == "Location" else None

    def read1(self, amt: int = -1) -> bytes:
        if self._stall:
            raise socket.timeout("timed out")
        out, self._body = self._body[:amt], self._body[amt:]
        return out


class Conn:
    def __init__(self, host: str, plan: "Plan") -> None:
        self.host, self.plan, self.closed = host, plan, False

    def request(self, method: str, url: str, headers: dict[str, str]) -> None:
        self.plan.asked.append((self.host, url))

    def getresponse(self) -> Resp:
        return self.plan.answers.pop(0)

    def close(self) -> None:
        self.closed = True


class Plan:
    def __init__(self, *answers: Resp | Exception) -> None:
        self.answers, self.asked, self.conns = list(answers), [], []
        self.sleeps: list[float] = []

    def connect(self, host: str) -> Conn:
        if self.answers and isinstance(self.answers[0], Exception):
            raise self.answers.pop(0)
        c = Conn(host, self)
        self.conns.append(c)
        return c

    def fetch(self, url: str = URL) -> bytes:
        return net.fetch(url, connect=self.connect, sleep=self.sleeps.append)


def test_the_tag_archive_follows_the_redirect_to_codeload():
    plan = Plan(Resp(302, location="https://codeload.github.com/x/y/tar.gz/refs/tags/v3.1.1"), Resp(200, b"DUMMY"))
    assert plan.fetch() == b"DUMMY"
    assert [h for h, _ in plan.asked] == ["github.com", "codeload.github.com"]
    assert all(c.closed for c in plan.conns)


@pytest.mark.parametrize("first", [ConnectionRefusedError("refused"), socket.timeout("timed out"), Resp(503)],
                         ids=["refused", "connect-timeout", "5xx"])
def test_a_connection_failure_or_5xx_is_retried(first):
    plan = Plan(first, Resp(200, b"DUMMY"))
    assert plan.fetch() == b"DUMMY" and plan.sleeps == [net.PAUSE_S]


def test_retries_are_bounded():
    plan = Plan(*(ConnectionRefusedError("refused") for _ in range(net.TRIES + 2)))
    with pytest.raises(net.FetchError):
        plan.fetch()
    assert len(plan.sleeps) == net.TRIES - 1


def test_a_stalled_read_is_a_retried_failure_not_a_hang():
    plan = Plan(Resp(200, b"DUMMY", stall=True), Resp(200, b"DUMMY"))
    assert plan.fetch() == b"DUMMY"


def test_a_client_error_is_not_retried():
    plan = Plan(Resp(404), Resp(200, b"DUMMY"))
    with pytest.raises(net.FetchError):
        plan.fetch()
    assert plan.sleeps == [] and len(plan.asked) == 1


@pytest.mark.parametrize("where", ["http://codeload.github.com/x", "ftp://example.org/x"])
def test_a_redirect_off_https_is_refused(where):
    plan = Plan(Resp(301, location=where))
    with pytest.raises(net.FetchError):
        plan.fetch()
    assert len(plan.asked) == 1


def test_endless_redirects_stop():
    plan = Plan(*(Resp(302, location="/again") for _ in range(net.REDIRECTS + 1)))
    with pytest.raises(net.FetchError):
        plan.fetch()
    assert len(plan.asked) == net.REDIRECTS + 1


def test_an_oversized_body_is_refused(monkeypatch):
    monkeypatch.setattr(net, "SIZE_MAX", 8)
    plan = Plan(Resp(200, b"0123456789"))
    with pytest.raises(net.FetchError):
        plan.fetch()


def test_the_real_connection_is_ipv4_with_its_own_timeouts(monkeypatch):
    """Адреса — только A-записи (`net4`), соединение — по адресу через `connect4`: 5 с, чтение 10 с; TLS —
    по имени хоста; умолчаний библиотеки нет."""
    seen: dict[str, object] = {}

    def addrs(host: str, port: int) -> list:
        seen["resolve"] = (host, port)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.10", port))]

    def connect4(host: str, port: int, timeout: float, connect_timeout: float) -> object:
        seen["connect"] = (host, port, timeout, connect_timeout)
        return object()

    class Ctx:
        def wrap_socket(self, sock: object, server_hostname: str) -> object:
            seen["tls"] = server_hostname
            return sock

    monkeypatch.setattr(net4, "getaddrinfo4", addrs)
    monkeypatch.setattr(net4, "connect4", connect4)
    monkeypatch.setattr(ssl, "create_default_context", Ctx)
    net._connect("github.com")
    assert seen == {"resolve": ("github.com", 443), "connect": ("192.0.2.10", 443, net.READ_S, net.CONNECT_S),
                    "tls": "github.com"}
    assert net.CONNECT_S <= 5 and net.READ_S <= 10 and net.RESOLVE_S <= 10


def test_a_resolver_that_hangs_is_a_refusal_in_time(monkeypatch):
    gate = threading.Event()
    asked: list[str] = []

    def hang(host: str, port: int) -> list:
        asked.append(host)
        gate.wait()
        return []

    monkeypatch.setattr(net4, "getaddrinfo4", hang)
    monkeypatch.setattr(net, "RESOLVE_S", 0.05)
    sleeps: list[float] = []
    started = time.monotonic()
    try:
        with pytest.raises(net.FetchError):
            net.fetch(URL, sleep=sleeps.append)
    finally:
        gate.set()
    assert time.monotonic() - started < 5, "разрешение имени ждали без потолка"
    assert len(asked) == net.TRIES and len(sleeps) == net.TRIES - 1


def test_a_trickling_download_is_cut_by_the_speed_floor(monkeypatch):
    monkeypatch.setattr(net, "CHUNK", 1)
    ticks = iter(range(0, 10_000, 11))
    plan = Plan(*(Resp(200, b"DUMMY" * 100) for _ in range(net.TRIES)))
    with pytest.raises(net.FetchError):
        net.fetch(URL, connect=plan.connect, sleep=plan.sleeps.append, clock=lambda: float(next(ticks)))
    assert len(plan.sleeps) == net.TRIES - 1, "медленная отдача — сбой, который повторяют"


class Trickle(Resp):
    """Отдача по байту раз в `step` секунд; `length` — сколько тела не дошло (как у `HTTPResponse`)."""

    def __init__(self, body: bytes, clock: list[float], step: float, length: int = 0) -> None:
        super().__init__(200, body)
        self._clock, self._step, self.length = clock, step, length

    def read1(self, amt: int = -1) -> bytes:
        self._clock[0] += self._step
        return super().read1(1)


@pytest.mark.parametrize("bad", [lambda c: Trickle(b"D" * 64, c, net.SPEED_S / 2), lambda c: Trickle(b"DUM", c, 0.0, 2)],
                         ids=["trickle", "cut"])
def test_a_trickle_and_a_cut_file_are_retried(bad):
    clock = [0.0]
    plan = Plan(bad(clock), Resp(200, b"DUMMY"))
    assert net.fetch(URL, connect=plan.connect, sleep=plan.sleeps.append, clock=lambda: clock[0]) == b"DUMMY"
