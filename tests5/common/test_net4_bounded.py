"""Вызов со сроком в потоке-демоне (`common/deadline.bounded`) — одна сущность для разрешения имён: соединения
`net4`, имена списка входа файервола и собственное имя сервера у slots.

Цена ошибки: разрешение имени без срока ждёт резолвер системы до 30 с (по 5 с на попытку к каждому из трёх
серверов `resolv.conf`) при правиле «наружу не дольше 10 с»; отказ резолвера, подменённый тайм-аутом, — «DNS
молчит» там, где имя не существует.
"""
from __future__ import annotations

import socket
import threading

import pytest

from awgbot.agent.firewall import _net as fw_net
from awgbot.agent.slots import _net as slots_net
from awgbot.common import deadline, net4


class _Hang:
    """Резолвер, который не отвечает, пока тест его не отпустит."""

    def __init__(self) -> None:
        self.release, self.asked = threading.Event(), threading.Event()

    def __call__(self, *args, **kw):
        self.asked.set()
        self.release.wait(5)
        return []


def test_the_answer_of_the_call_comes_back_as_is():
    assert deadline.bounded(lambda a, b: a + b, 2, 3, timeout=5.0, name="t") == 5


def test_a_failure_of_the_call_comes_back_as_is_and_is_not_a_timeout():
    def boom():
        raise socket.gaierror(-2, "Name or service not known")

    with pytest.raises(socket.gaierror) as e:
        deadline.bounded(boom, timeout=5.0, name="t")
    assert not isinstance(e.value, TimeoutError)


def test_a_call_past_its_timeout_is_late_and_the_thread_does_not_hold_the_exit():
    hang = _Hang()
    try:
        with pytest.raises(deadline.Late):
            deadline.bounded(hang, timeout=0.05, name="net4-test-hang")
        assert hang.asked.is_set() and not hang.release.is_set()
        left = [t for t in threading.enumerate() if t.name == "net4-test-hang"]
        assert left and all(t.daemon for t in left), "поток держал бы выход процесса"
        assert issubclass(deadline.Late, TimeoutError)
    finally:
        hang.release.set()


def test_resolve4_bounds_the_resolver_and_asks_only_for_ipv4(monkeypatch):
    seen = []

    def fake(host, port, family=0, type=0, *rest):
        seen.append((family, type))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.7", port))]

    monkeypatch.setattr(net4.socket, "getaddrinfo", fake)
    assert net4.resolve4("vpn.example.org", 443, 5.0) == [("192.0.2.7", 443)]
    assert seen == [(socket.AF_INET, socket.SOCK_STREAM)]

    hang = _Hang()
    monkeypatch.setattr(net4.socket, "getaddrinfo", hang)
    try:
        with pytest.raises(TimeoutError):
            net4.resolve4("vpn.example.org", 443, 0.05)
        assert not hang.release.is_set()
    finally:
        hang.release.set()


@pytest.mark.parametrize("dns", [fw_net.Dns, slots_net.Dns])
def test_the_names_of_the_agent_fail_in_their_timeout_with_a_plain_timeout(monkeypatch, dns):
    hang = _Hang()
    monkeypatch.setattr(socket, "getaddrinfo", hang)
    try:
        with pytest.raises(TimeoutError) as e:
            dns(timeout=0.05).resolve("vpn.example.org")
        assert not isinstance(e.value, deadline.Late) and not hang.release.is_set()
    finally:
        hang.release.set()


@pytest.mark.parametrize("dns", [fw_net.Dns, slots_net.Dns])
def test_a_refusal_of_the_dns_reaches_the_names_of_the_agent_as_is(monkeypatch, dns):
    def refuse(*args, **kw):
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    with pytest.raises(OSError) as e:
        dns(timeout=5.0).resolve("vpn.example.org")
    assert isinstance(e.value, socket.gaierror)
