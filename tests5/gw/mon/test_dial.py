"""Проба выхода наружу шлюза (`build._dial`): только IPv4, разрешение имени цели — в пределах срока пробы,
по одной попытке на адрес со сроком пробы.

Цена ошибки: AAAA цели — коннект мимо канала, проба «нет выхода» на живом пути; имя цели без срока — такт
висит на молчащем резолвере до 30 с; вторая попытка после быстрого отказа — лишний коннект с адреса
локальной сети и замер пробы, сдвинутый на неё.
"""
from __future__ import annotations

import socket
import threading

import pytest

from awgbot.agent.gw.mon import build as mon_build
from awgbot.common import net4

ADDRS = [("192.0.2.1", 443), ("192.0.2.2", 443)]


class _Sock:
    closed = False

    def close(self):
        self.closed = True


class _Net:
    def __init__(self, monkeypatch, *, ok=()):
        self.asked: list[tuple[int, int]] = []
        self.tries: list[tuple[tuple[str, int], float]] = []
        self.ok, self.socks = set(ok), []
        monkeypatch.setattr(net4.socket, "getaddrinfo", self._resolve)
        monkeypatch.setattr(mon_build.socket, "create_connection", self._connect)

    def _resolve(self, host, port, family=0, type=0, *rest):
        self.asked.append((family, type))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", sa) for sa in ADDRS]

    def _connect(self, sa, timeout=None, source_address=None):
        self.tries.append((sa, timeout))
        if sa in self.ok:
            self.socks.append(_Sock())
            return self.socks[-1]
        raise ConnectionRefusedError("refused")


def test_the_target_is_asked_for_ipv4_only_and_the_first_answer_is_closed(monkeypatch):
    net = _Net(monkeypatch, ok=[ADDRS[1]])
    mon_build._dial("probe.example.org", 443, 3.0)
    assert net.asked == [(socket.AF_INET, socket.SOCK_STREAM)]
    assert net.tries == [(ADDRS[0], 3.0), (ADDRS[1], 3.0)]
    assert net.socks[0].closed


def test_every_address_gets_one_attempt_and_the_last_refusal_comes_back(monkeypatch):
    net = _Net(monkeypatch)
    with pytest.raises(ConnectionRefusedError):
        mon_build._dial("probe.example.org", 443, 3.0)
    assert [sa for sa, _t in net.tries] == ADDRS, "второй проход после быстрого отказа"


def test_a_target_without_an_a_record_fails_without_attempts(monkeypatch):
    net = _Net(monkeypatch)
    monkeypatch.setattr(net4.socket, "getaddrinfo", lambda *a, **kw: [])
    with pytest.raises(OSError):
        mon_build._dial("probe.example.org", 443, 3.0)
    assert net.tries == []


def test_a_silent_resolver_fails_the_probe_in_its_timeout(monkeypatch):
    net = _Net(monkeypatch)
    release = threading.Event()

    def hang(*args, **kw):
        release.wait(5)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", sa) for sa in ADDRS]

    monkeypatch.setattr(net4.socket, "getaddrinfo", hang)
    try:
        with pytest.raises(TimeoutError):
            mon_build._dial("probe.example.org", 443, 0.05)
        assert net.tries == [] and not release.is_set()
    finally:
        release.set()
