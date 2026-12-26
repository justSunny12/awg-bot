"""Повтор постановки маршрута политики тем же образом (`active_put`, `slot_put`) сверяет ядро: маршрут, не вставший
прошлым вызовом, снова назван в `missed`, а как только его линк есть — ставится тем же вызовом; образ не меняется
(`changed` — false).

Цена ошибки: агент повторяет переключение на слот, пока маршрут не встал (долг маршрута); повтор, ответивший «всё
встало» без взгляда в ядро, гасит долг, а маршрут таблицы ведёт в прежний, мёртвый линк до такта службы хоста —
зонды нового слота идут не тем путём, и их неудачи ведут к ложному переключению.
"""
from __future__ import annotations

import pytest

from tests5.core.route import _make
from tests5.core.route._ip import _locked
from tests5.core.route._make import T

ABSENT = "awggw9"             # линка пока нет


@pytest.fixture()
def ip(core_system):
    _nft, ip = _make.host(core_system)
    return ip


def _missed(got):
    return [(m.part, m.slot, m.why) for m in got.missed]


@pytest.mark.parametrize("op, kw, part, slot, table", [
    ("route.active_put", {"link": ABSENT}, "route", None, T),
    ("route.slot_put", {"slot": 3, "link": ABSENT, "via": None}, "slot_route", 3, T + 3),
], ids=["active_put", "slot_put"])
def test_a_repeat_names_the_missing_route_again_and_sets_it_once_the_link_is_up(core_system, core_as, ip,
                                                                               op, kw, part, slot, table):
    agent = core_as("agent")
    first = agent.call(op, table=T, **kw)
    assert first.changed is True and _missed(first) == [(part, slot, "no_link")], first
    again = agent.call(op, table=T, **kw)
    assert again.changed is False, again
    assert _missed(again) == [(part, slot, "no_link")], "повтор ответил «всё встало», не глядя в ядро"
    ip.link(ABSENT)
    third = agent.call(op, table=T, **kw)
    assert (third.changed, third.missed) == (False, ()), third
    assert ip.default_dev(table) == ABSENT, "повтор при поднятом линке маршрут не поставил"


def test_a_repeat_puts_back_a_route_the_kernel_lost(core_system, core_as, ip):
    """Линк переподняли — ядро убрало его маршруты; повтор той же постановки возвращает маршрут сразу, не ждёт такта."""
    agent = core_as("agent")
    agent.call("route.active_put", table=T, link="awggw1")
    with _locked(ip.state) as w:
        w["routes"].pop(str(T), None)
    got = agent.call("route.active_put", table=T, link="awggw1")
    assert (got.changed, got.missed) == (False, ()), got
    assert ip.default_dev(T) == "awggw1", "повтор не вернул маршрут, снятый мимо службы хоста"

