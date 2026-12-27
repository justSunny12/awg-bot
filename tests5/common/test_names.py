"""Имя в адреса со сроком (`common/names.lookup`) и память ответов (`Remembered`) — одно правило для файервола
сервера, SSH-доступа шлюза, собственного имени сервера и зонда службы хоста.

Цена ошибки: моргнувший DNS опустошает список входа — администратор снаружи заперт; запомненный неответ держит
вошедшего снаружи запертым весь срок памяти; имя не по форме роняет каждую сборку таблицы; у собственного имени
сервера порядок ответа резолвера теряется — шлюзам уходит другой его адрес; AAAA в ответе там, где годен
только IPv4.
"""
from __future__ import annotations

import socket
import threading
from typing import Any

import pytest

from awgbot.agent.firewall import _net as fw_net
from awgbot.agent.gw.sshaccess import names as gw_names
from awgbot.agent.slots import _net as slots_net
from awgbot.common.names import TTL, Remembered, lookup

pytestmark = pytest.mark.unit

NAME = "home.example.org"
WAIT_S = 5                                              # предел провала ожидания, а не ожидание успеха


def _infos(*addrs: str) -> list[tuple[Any, ...]]:
    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (a, 0)) for a in addrs]


class Port:
    """Порт сети: ответ или отказ по очереди теста, вопросы — в `asked`."""

    def __init__(self, *turns: list[str] | BaseException) -> None:
        self.turns = list(turns)
        self.asked: list[str] = []

    def resolve(self, name: str) -> list[str]:
        self.asked.append(name)
        turn = self.turns.pop(0)
        if isinstance(turn, BaseException):
            raise turn
        return turn


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


# ── запрос со сроком ─────────────────────────────────────────────────────────

def test_a_late_answer_is_a_plain_timeout_and_a_refusal_is_given_as_is():
    gate = threading.Event()
    try:
        with pytest.raises(TimeoutError) as late:
            lookup(NAME, lambda name: gate.wait(WAIT_S) and _infos("192.0.2.1"), timeout=0.0, thread="DUMMY")
    finally:
        gate.set()
    assert type(late.value) is TimeoutError
    refusal = socket.gaierror(socket.EAI_NONAME, "DUMMY")

    def refuse(name: str) -> list[tuple[Any, ...]]:
        raise refusal
    with pytest.raises(socket.gaierror) as got:
        lookup(NAME, refuse, timeout=WAIT_S, thread="DUMMY")
    assert got.value is refusal


@pytest.mark.parametrize("dns", [fw_net.Dns, gw_names.Dns, slots_net.Dns], ids=["firewall", "gw", "slots"])
def test_a_name_the_codec_refuses_is_an_os_error_for_every_port(monkeypatch, dns):
    monkeypatch.setattr(socket, "getaddrinfo", lambda name, *a, **k: name.encode("idna"))
    with pytest.raises(OSError) as got:
        dns().resolve("a..example.org")
    assert isinstance(got.value.__cause__, UnicodeError)


@pytest.mark.parametrize("dns, thread, family, answer", [
    (fw_net.Dns, "awg-fw-names", socket.AF_UNSPEC, ["192.0.2.1", "192.0.2.9"]),
    (gw_names.Dns, "awg-gw-names", socket.AF_UNSPEC, ["192.0.2.1", "192.0.2.9"]),
    (slots_net.Dns, "awg-slots-names", socket.AF_INET, ["192.0.2.9", "192.0.2.1", "192.0.2.9"]),
], ids=["firewall", "gw", "slots"])
def test_every_port_asks_its_family_in_its_thread_and_keeps_its_order(monkeypatch, dns, thread, family, answer):
    """Список входа — набор: без повторов, по порядку строк. Собственное имя сервера — первый адрес резолвера."""
    seen: list[tuple[str, bool, int]] = []

    def ask(name: str, port: Any, family: int = 0, *_a: Any, **_k: Any) -> list[tuple[Any, ...]]:
        me = threading.current_thread()
        seen.append((me.name, me.daemon, int(family)))
        return _infos("192.0.2.9", "192.0.2.1", "192.0.2.9")
    monkeypatch.setattr(socket, "getaddrinfo", ask)
    assert dns().resolve(NAME) == answer
    assert seen == [(thread, True, int(family))]


# ── память ответов ───────────────────────────────────────────────────────────

def test_an_answer_is_remembered_for_its_time_and_asked_again_after_it():
    port, clock = Port(["192.0.2.1"], ["192.0.2.2"]), Clock()
    memory = Remembered(port, monotonic=clock)
    assert memory.resolve(NAME) == ["192.0.2.1"]
    clock.now += TTL - 1
    assert memory.resolve(NAME) == ["192.0.2.1"] and memory.fresh([NAME]) == {NAME: ["192.0.2.1"]}
    assert port.asked == [NAME], "резолвер спрошен при годном ответе памяти"
    clock.now += 1
    assert memory.fresh([NAME]) == {}, "просроченный ответ назван годным"
    assert memory.resolve(NAME) == ["192.0.2.2"]


@pytest.mark.parametrize("refusal", [OSError("DUMMY"), TimeoutError("DUMMY"), UnicodeError("DUMMY")],
                         ids=["refused", "late", "codec"])
def test_a_silent_dns_leaves_the_old_answer_and_is_not_remembered(refusal):
    port, clock = Port(["192.0.2.1"], refusal, ["192.0.2.2"]), Clock()
    memory = Remembered(port, monotonic=clock)
    memory.resolve(NAME)
    clock.now += TTL
    assert memory.resolve(NAME) == ["192.0.2.1"], "молчащий DNS опустошил прежний ответ"
    assert memory.fresh([NAME]) == {}, "неответ продлил прежний ответ"
    assert memory.resolve(NAME) == ["192.0.2.2"], "неответ запомнен: резолвер не спрошен снова"


def test_a_silent_dns_without_an_old_answer_is_empty_and_is_asked_again():
    port = Port(OSError("DUMMY"), ["192.0.2.1"])
    memory = Remembered(port, monotonic=Clock())
    assert memory.resolve(NAME) == [] and memory.fresh([NAME]) == {}
    assert memory.resolve(NAME) == ["192.0.2.1"]


def test_the_memory_gives_copies_without_the_ipv6_zone_and_repeats():
    memory = Remembered(Port(["fe80::1%eth0", "192.0.2.9", "192.0.2.9"]), monotonic=Clock())
    for take in (memory.resolve, lambda n: memory.fresh([n])[n]):
        got = take(NAME)
        assert got == ["192.0.2.9", "fe80::1"]
        got.clear()
    assert memory.resolve(NAME) == ["192.0.2.9", "fe80::1"], "правка ответа спросившим испортила память"
