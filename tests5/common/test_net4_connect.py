"""Соединение только по IPv4 (`common/net4.connect4`): имя разрешается один раз, всё соединение — с
разрешением имени — укладывается в общий срок по монотонным часам, попытка — не дольше своего срока.

Цена ошибки: второе разрешение имени и попытки без общего срока — у имени с четырьмя адресами до 40 с до
первого байта при правиле «наружу не дольше 10 с»; вызывающий, рассчитавший свой такт на 10 с, ждёт вчетверо.
"""
from __future__ import annotations

import socket
import threading

import pytest

from awgbot.common import net4

ADDRS = [("192.0.2.1", 443), ("192.0.2.2", 443), ("192.0.2.3", 443), ("192.0.2.4", 443)]


class _Net:
    """Подставные часы, резолвер и соединения: каждая попытка «висит» весь свой срок и отказывает,
    кроме адресов из `ok`; разрешение имени занимает `resolve_s`."""

    def __init__(self, monkeypatch, *, addrs=ADDRS, ok=(), resolve_s: float = 0.0):
        self.now = 1000.0
        self.resolves = 0
        self.tries: list[tuple[tuple[str, int], float]] = []
        self.addrs, self.ok, self.resolve_s = addrs, set(ok), resolve_s
        monkeypatch.setattr(net4, "_clock", lambda: self.now)
        monkeypatch.setattr(net4, "getaddrinfo4", self._resolve)
        monkeypatch.setattr(net4.socket, "create_connection", self._connect)

    def _resolve(self, host, port):
        self.resolves += 1
        self.now += self.resolve_s
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", sa) for sa in self.addrs]

    def _connect(self, sa, timeout, source_address=None):
        self.tries.append((sa, timeout))
        if sa in self.ok:
            return _Sock()
        self.now += timeout
        raise TimeoutError("timed out")

    def spent(self) -> float:
        return self.now - 1000.0


class _Sock:
    timeout: float | None = -1.0

    def settimeout(self, t):
        self.timeout = t


def test_the_name_is_resolved_once_and_the_whole_connect_keeps_the_common_deadline(monkeypatch):
    net = _Net(monkeypatch)
    with pytest.raises(OSError):
        net4.connect4("vpn.example.org", 443)
    assert net.resolves == 1, "имя разрешено повторно"
    assert net.spent() <= net4.TIMEOUT_S, net.tries
    assert all(t <= net4.CONNECT_S for _sa, t in net.tries), net.tries


def test_the_time_of_the_resolution_counts_towards_the_deadline(monkeypatch):
    net = _Net(monkeypatch, resolve_s=7.0)
    with pytest.raises(OSError):
        net4.connect4("vpn.example.org", 443)
    assert net.spent() <= net4.TIMEOUT_S, net.tries
    assert net.tries and net.tries[0][1] == pytest.approx(3.0), net.tries


def test_a_resolution_that_eats_the_deadline_leaves_no_attempt(monkeypatch):
    net = _Net(monkeypatch, resolve_s=net4.TIMEOUT_S + 1)
    with pytest.raises(TimeoutError):
        net4.connect4("vpn.example.org", 443)
    assert net.tries == []


def test_a_shorter_timeout_of_the_caller_bounds_the_whole_connect(monkeypatch):
    net = _Net(monkeypatch)
    with pytest.raises(OSError):
        net4.connect4("vpn.example.org", 443, timeout=4.0)
    assert net.spent() <= 4.0 and net.tries[0][1] == 4.0, net.tries


def test_the_second_pass_goes_over_the_same_addresses_within_the_deadline(monkeypatch):
    """Два адреса по 2 с: проход, второй проход по тем же адресам — оба в сроке, имя одно."""
    net = _Net(monkeypatch, addrs=ADDRS[:2])
    with pytest.raises(OSError):
        net4.connect4("vpn.example.org", 443, connect_timeout=2.0)
    assert [sa for sa, _t in net.tries] == ADDRS[:2] * 2 and net.resolves == 1, net.tries


def test_the_first_answering_address_wins_and_the_socket_keeps_the_timeout_of_the_caller(monkeypatch):
    net = _Net(monkeypatch, ok=[ADDRS[1]])
    sock = net4.connect4("vpn.example.org", 443, timeout=7.0)
    assert isinstance(sock, _Sock) and sock.timeout == 7.0
    assert [sa for sa, _t in net.tries] == ADDRS[:2]


def test_without_an_a_record_the_connect_fails_without_attempts(monkeypatch):
    net = _Net(monkeypatch, addrs=[])
    with pytest.raises(OSError) as e:
        net4.connect4("vpn.example.org", 443)
    assert not isinstance(e.value, TimeoutError) and net.tries == []


def test_a_longer_timeout_of_the_caller_does_not_stretch_the_connect_past_the_rule(monkeypatch):
    net = _Net(monkeypatch)
    with pytest.raises(OSError):
        net4.connect4("vpn.example.org", 443, timeout=30.0)
    assert net.spent() <= net4.TIMEOUT_S, net.tries


def test_a_resolver_that_hangs_fails_the_connect_in_time_without_attempts(monkeypatch):
    """Резолвер системы молчит (недоступные серверы `resolv.conf`): соединение отказывает в свой срок,
    не дождавшись резолвера, и ни одной попытки соединения не делает."""
    net = _Net(monkeypatch)
    release, asked = threading.Event(), threading.Event()

    def hang(host, port):
        asked.set()
        release.wait(5)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", sa) for sa in ADDRS]

    monkeypatch.setattr(net4, "getaddrinfo4", hang)
    try:
        with pytest.raises(TimeoutError):
            net4.connect4("vpn.example.org", 443, timeout=0.2)
        assert asked.is_set() and not release.is_set(), "резолвер не спрошен или дождались его ответа"
        assert net.tries == []
    finally:
        release.set()
