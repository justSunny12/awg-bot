"""Список входа в наборы: туннельные записи — в пределах своей подсети пользователей; имена — разом.

Цена ошибки: при подсети, названной в списке целиком, в окне переезда туннельные записи двух соседних подсетей
склеиваются в общую сеть вне каждой из них — служба хоста отвергает всю таблицу, и сверка отказывает каждый такт;
имена разрешаются подряд — N молчащих имён стоят N сроков порта, и чтение списка с тактом сверки упираются в свой
потолок уже на двух; ответы, пришедшие не по порядку, переставляют пометки имён и список неразрешившихся.
"""
from __future__ import annotations

import ipaddress
import socket
import threading
from functools import partial

import pytest

from awgbot.agent.firewall._net import Dns
from awgbot.agent.firewall.spec.allow import allowed, shape
from awgbot.agent.firewall.spec.resolve import resolve_many
from awgbot.common.names import Remembered
from awgbot.common.nets import classify

MAIN, MOVING = "10.8.0.0/24", "10.8.1.0/24"
WAIT_S = 5                                                  # предохранитель: без него сломанный тест висел бы


def _none(names):
    return {n: [] for n in names}


class _Port:
    """Порт имён `common/names.Names` поверх функции теста."""

    def __init__(self, fn) -> None:
        self.resolve = fn


def _many(fn):
    return partial(resolve_many, Remembered(_Port(fn), monotonic=lambda: 0.0))


def _held() -> dict[str, list[str]]:
    return {}


def test_tunnel_entries_of_two_neighbour_user_subnets_are_not_glued_into_one_net():
    got = allowed([MAIN, MOVING, "10.8.1.5"], _none, _held, [MAIN, MOVING])
    assert got.tunnel4 == [MAIN, MOVING]
    tunnel = [ipaddress.IPv4Network(t) for t in (MAIN, MOVING)]
    assert all(any(ipaddress.IPv4Network(e).subnet_of(t) for t in tunnel) for e in got.tunnel4), got.tunnel4


def test_tunnel_entries_inside_one_subnet_still_lose_their_overlaps():
    got = allowed(["10.8.1.0/25", "10.8.1.5", "10.8.0.7"], _none, _held, [MAIN, MOVING])
    assert got.tunnel4 == ["10.8.0.7/32", "10.8.1.0/25"]


def test_the_names_of_the_list_are_resolved_at_once():
    names = {"a.example.org": "192.0.2.1", "b.example.org": "198.51.100.2", "c.example.org": "203.0.113.3"}
    gate = threading.Barrier(len(names), timeout=WAIT_S)     # проходят только все разом

    def resolve(name: str) -> list[str]:
        try:
            gate.wait()
        except threading.BrokenBarrierError:
            return []
        return [names[name]]

    got = allowed(list(names), _many(resolve), _held, [MAIN])
    assert got.bad == []
    assert got.hosts == {n: [f"{a}/32"] for n, a in names.items()}


def test_answers_out_of_order_keep_the_order_of_the_list():
    later = threading.Event()

    def resolve(name: str) -> list[str]:
        if name == "a.example.org":
            later.wait(WAIT_S)                               # первое имя отвечает последним
            return []
        later.set()
        return [] if name == "b.example.org" else ["192.0.2.9"]

    got = allowed(["a.example.org", "c.example.org", "b.example.org", "a.example.org"], _many(resolve), _held,
                  [MAIN])
    assert got.bad == ["a.example.org", "b.example.org", "a.example.org"]
    assert list(got.hosts) == ["c.example.org"] and got.v4 == ["192.0.2.9/32"]


def test_a_refusal_of_the_resolver_goes_up_as_before():
    def resolve(name: str) -> list[str]:
        raise RuntimeError(name)

    with pytest.raises(RuntimeError):
        allowed(["a.example.org", "b.example.org"], _many(resolve), _held, [MAIN])


@pytest.mark.parametrize("name", ["home..example.org", ".example.org", "a" * 64 + ".example.org"])
def test_a_name_with_a_bad_label_is_not_an_entry(name):
    """Кодек имён отвергает такое имя исключением не вида `OSError`: принятая запись роняла бы каждую сборку таблицы."""
    with pytest.raises(ValueError):
        classify(name)
    assert shape(name) == "host"


def test_a_name_with_a_final_dot_is_still_an_entry():
    assert classify("Home.Example.org.") == ("host", "home.example.org.")


def test_a_name_the_codec_refuses_is_an_unresolved_name_not_a_crash(monkeypatch):
    """Мимо проверки записи имя приходит из прежней версии и правки файла: порт отвечает «не разрешилось»."""
    monkeypatch.setattr(socket, "getaddrinfo", lambda name, *a: name.encode("idna"))   # кодек — как у настоящего
    with pytest.raises(OSError):
        Dns().resolve("home..example.org")
    assert resolve_many(Remembered(Dns(), monotonic=lambda: 0.0), ["home..example.org"]) == {"home..example.org": []}
