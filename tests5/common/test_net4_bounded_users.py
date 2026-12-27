"""Разрешение имён со сроком у трёх потребителей потока со сроком (`deadline.bounded`, `names.lookup`) — зонд службы хоста (`core/route/probe.resolve4`),
список входа шлюза (`agent/gw/sshaccess/names.Dns`), авторитетная запись (`common/dnsauth.SystemNet.lookup`):
исполнение в своём потоке-демоне с прежним именем и прежние исходы — срок вышел, резолвер отказал, имя не по
форме кодека, иной сбой.

Цена ошибки: зонд, отдающий исключение вместо «не разрешилось», срывал бы замер; `Late` вместо `TimeoutError`
у списка входа — другой тип в журнале и у обработчиков.
"""
from __future__ import annotations

import socket
import threading
from typing import Any

import pytest

from awgbot.agent.gw.sshaccess.names import Dns
from awgbot.common import dnsauth
from awgbot.core.route import probe

pytestmark = pytest.mark.unit

ADDR = ("192.0.2.7", 443)
ANSWER = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ADDR)]


@pytest.fixture
def gate():
    ev = threading.Event()
    yield ev
    ev.set()                                            # повисший поток отпускается


def _seen(box: list[Any], out: Any):
    def lookup(*_a: Any, **_k: Any) -> Any:
        box.append((threading.current_thread().name, threading.current_thread().daemon))
        return out
    return lookup


def _raising(exc: BaseException):
    def lookup(*_a: Any, **_k: Any) -> Any:
        raise exc
    return lookup


# ── зонд службы хоста ────────────────────────────────────────────────────────

def test_the_probe_resolves_in_its_named_daemon_thread(monkeypatch):
    seen: list[Any] = []
    monkeypatch.setattr(probe.socket, "getaddrinfo", _seen(seen, ANSWER))
    assert probe.resolve4("example.org", 443, 5.0) == ADDR
    assert seen == [("core-probe-resolve", True)]


@pytest.mark.parametrize("exc", [socket.gaierror(-2, "DUMMY"), UnicodeError("label"), ValueError("DUMMY")],
                         ids=["refused", "codec", "other"])
def test_the_probe_reads_any_resolver_failure_as_not_resolved(monkeypatch, exc):
    monkeypatch.setattr(probe.socket, "getaddrinfo", _raising(exc))
    assert probe.resolve4("example.org", 443, 5.0) is None


def test_the_probe_does_not_wait_past_its_time(monkeypatch, gate):
    monkeypatch.setattr(probe.socket, "getaddrinfo", lambda *a, **k: gate.wait(5) and ANSWER)
    assert probe.resolve4("example.org", 443, 0.0) is None


def test_the_probe_takes_an_address_as_is_without_a_thread(monkeypatch):
    monkeypatch.setattr(probe.socket, "getaddrinfo", _raising(AssertionError("резолвер спрошен")))
    assert probe.resolve4("192.0.2.9", 80, 0.0) == ("192.0.2.9", 80)


# ── список входа шлюза ───────────────────────────────────────────────────────

def test_the_login_list_resolves_in_its_named_daemon_thread():
    seen: list[Any] = []
    assert Dns(timeout=5.0, lookup=_seen(seen, ANSWER)).resolve("example.org") == ["192.0.2.7"]
    assert seen == [("awg-gw-names", True)]


def test_the_login_list_late_is_a_plain_timeout_error(gate):
    with pytest.raises(TimeoutError) as got:
        Dns(timeout=0.0, lookup=lambda name: gate.wait(5) and ANSWER).resolve("example.org")
    assert type(got.value) is TimeoutError and "example.org" in str(got.value)


def test_the_login_list_codec_refusal_is_an_os_error():
    with pytest.raises(OSError) as got:
        Dns(timeout=5.0, lookup=_raising(UnicodeError("label"))).resolve("example.org")
    assert isinstance(got.value.__cause__, UnicodeError)


def test_the_login_list_resolver_refusal_is_given_as_is():
    exc = socket.gaierror(-2, "DUMMY")
    with pytest.raises(socket.gaierror) as got:
        Dns(timeout=5.0, lookup=_raising(exc)).resolve("example.org")
    assert got.value is exc


# ── авторитетная запись ──────────────────────────────────────────────────────

def test_the_authority_lookup_resolves_in_its_named_daemon_thread(monkeypatch):
    seen: list[Any] = []
    monkeypatch.setattr(dnsauth.socket, "getaddrinfo", _seen(seen, ANSWER))
    assert dnsauth.SystemNet().lookup("example.org", 5.0) == ["192.0.2.7"]
    assert seen == [("awg-dnsauth", True)]


@pytest.mark.parametrize("exc", [socket.gaierror(-2, "DUMMY"), UnicodeError("label")], ids=["refused", "codec"])
def test_the_authority_lookup_reads_a_refusal_as_empty(monkeypatch, exc):
    monkeypatch.setattr(dnsauth.socket, "getaddrinfo", _raising(exc))
    assert dnsauth.SystemNet().lookup("example.org", 5.0) == []


def test_the_authority_lookup_does_not_wait_past_its_time(monkeypatch, gate):
    monkeypatch.setattr(dnsauth.socket, "getaddrinfo", lambda *a, **k: gate.wait(5) and ANSWER)
    assert dnsauth.SystemNet().lookup("example.org", 0.0) == []


def test_the_authority_lookup_gives_another_failure_as_is(monkeypatch):
    monkeypatch.setattr(dnsauth.socket, "getaddrinfo", _raising(RuntimeError("DUMMY")))
    with pytest.raises(RuntimeError):
        dnsauth.SystemNet().lookup("example.org", 5.0)


def test_the_host_service_does_not_take_the_network_clients():
    """Служба хоста берёт поток со сроком из лёгкого модуля: клиенты HTTP, IMAP и SMTP ей не нужны."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[2] / "awgbot" / "core"
    hits = [str(f) for f in root.rglob("*.py")
            if re.search(r"^\s*(?:from awgbot\.common import [^\n]*\bnet4\b|from awgbot\.common\.net4 |import awgbot\.common\.net4)",
                         f.read_text(encoding="utf-8"), re.M)]
    assert hits == [], hits
