"""Разрешение имён списка входа (`names.Dns`): срок на имя и зависшие запросы прежних имён.

Цена ошибки: DNS висит — каждое имя списка держит такт монитора дольше прежних трёх секунд; два зависших запроса
занимают все потоки, и следующие имена отваливаются по сроку, так и не спросив резолвер, — администратор снаружи
заперт, хотя его имя уже разрешается.
"""
from __future__ import annotations

import inspect
import socket
import threading

import pytest

from awgbot.agent.gw.sshaccess.model import RESOLVE_S
from awgbot.agent.gw.sshaccess.names import Dns

LIMIT_S = 10                     # предел провала ожидания в тесте, а не ожидание успеха


def _answer(addr: str) -> list[tuple[object, ...]]:
    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (addr, 0))]


class Resolver:
    """Подставной системный резолвер: имена `hung*` висят, пока тест их не отпустит."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.started: dict[str, threading.Event] = {}
        self.asked: list[str] = []

    def __call__(self, name: str) -> list[tuple[object, ...]]:
        self.asked.append(name)
        self.started.setdefault(name, threading.Event()).set()
        if name.startswith("hung"):
            self.release.wait(LIMIT_S)
            raise OSError("DUMMY resolver gave up")
        return _answer("198.51.100.7")

    def wait_started(self, name: str) -> None:
        ev = self.started.setdefault(name, threading.Event())
        assert ev.wait(LIMIT_S), f"запрос имени {name} не начался"


def test_a_name_gets_three_seconds_as_in_the_previous_release():
    assert RESOLVE_S == 3
    assert inspect.signature(Dns).parameters["timeout"].default == RESOLVE_S


def test_hung_lookups_of_earlier_names_do_not_take_the_time_of_the_next_name():
    resolver = Resolver()
    dns = Dns(timeout=LIMIT_S, lookup=resolver)
    hung: list[threading.Thread] = []
    try:
        for name in ("hung-1.example.org", "hung-2.example.org", "hung-3.example.org"):
            t = threading.Thread(target=lambda n=name: pytest.raises(OSError, dns.resolve, n), daemon=True)
            t.start()
            hung.append(t)
            resolver.wait_started(name)
        assert dns.resolve("home.example.org") == ["198.51.100.7"], "следующее имя потеряло срок за зависшими"
    finally:
        resolver.release.set()
        for t in hung:
            t.join(LIMIT_S)


def test_an_overdue_lookup_is_a_timeout_and_the_thread_is_left_behind():
    resolver = Resolver()
    dns = Dns(timeout=0, lookup=resolver)
    try:
        with pytest.raises(TimeoutError):
            dns.resolve("hung.example.org")
    finally:
        resolver.release.set()


def test_a_refusal_of_the_resolver_reaches_the_caller_as_it_is():
    def refuse(name: str) -> list[tuple[object, ...]]:
        raise socket.gaierror(socket.EAI_NONAME, "DUMMY no such name")
    with pytest.raises(socket.gaierror):
        Dns(timeout=LIMIT_S, lookup=refuse).resolve("none.example.org")


def test_addresses_are_unique_sorted_and_without_the_ipv6_zone():
    def answer(name: str) -> list[tuple[object, ...]]:
        return [*_answer("198.51.100.9"), *_answer("198.51.100.7"), *_answer("198.51.100.7"),
                (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("fe80::1%eth0", 0, 0, 2))]
    assert Dns(timeout=LIMIT_S, lookup=answer).resolve("home.example.org") == \
        ["198.51.100.7", "198.51.100.9", "fe80::1"]
