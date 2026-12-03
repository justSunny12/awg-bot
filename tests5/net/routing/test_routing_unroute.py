"""Маршрут таблицы доступа при пустом составе: строк слотов нет — такт снимает маршрут (`active_put(table, None)`).

Цена ошибки: образ службы хоста ведёт маршрут в линк ушедшего шлюза — каждую минуту навсегда лишние запуски `ip`;
снятие каждым тактом — лишний вызов службы хоста каждую минуту; снятие при живом слоте — трафик пользователей мимо
шлюза; отказ снятия, не повторённый, — тот же маршрут в никуда до перезапуска агента; стойкий отказ снятия,
сказанный каждым тактом, — строка журнала каждую минуту.
"""
from __future__ import annotations

import logging

from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import tick as tick_mod

from awgbot.core.route.model import PolicyMiss

from ._make import ON, World, slot, two
from ._run import one as _one
from ._run import tick as _tick


def _nones(w: World) -> int:
    return sum(1 for op, a in w.route.journal if op == "route.active_put" and a["link"] is None)


def _gone(w: World, n: int) -> None:
    """Снятие слота: перекладка, затем коммит — строки слота в составе больше нет."""
    w.rt.release(n)
    w.serves("Traffic").forget(n)
    w.slot_list = [s for s in w.slot_list if s.id != n]


def test_the_last_slot_gone_takes_the_route_once(make):
    w = _one(make)
    _gone(w, 1)
    _tick(w)
    assert _nones(w) == 1, "маршрут в линк ушедшего шлюза остался в образе"
    assert w.route.route is None
    _tick(w, 3)
    assert _nones(w) == 1, "снятие повторяется каждым тактом"


def test_slots_present_never_take_the_route(make):
    w = two(make)
    _gone(w, 1)
    _tick(w, 3)
    assert _nones(w) == 0 and w.route.route == "awg-gw2"


def test_a_refused_take_is_repeated_next_tick(make):
    w = _one(make)
    _gone(w, 1)
    w.route.refuse("route.active_put")
    _tick(w)
    assert _nones(w) == 1
    w.route.allow("route.active_put")
    _tick(w)
    assert _nones(w) == 2 and w.route.route is None, "отказ снятия не повторён"
    _tick(w, 2)
    assert _nones(w) == 2


def test_a_new_slot_after_the_take_and_its_departure_take_the_route_again(make):
    w = _one(make)
    _gone(w, 1)
    _tick(w)
    w.slot_list = [slot(2, device=902, preferred=True, created_at=w.clock.now().isoformat())]
    w.route.alive = {2}
    _tick(w, 2)
    assert w.route.route == "awg-gw2", "новый шлюз не понёс трафик"
    assert _nones(w) == 1
    _gone(w, 2)
    _tick(w)
    assert _nones(w) == 2, "маршрут нового шлюза после его ухода остался в образе"


def test_no_slots_from_the_start_take_the_route_once_per_process(make):
    w = make(settings=dict(ON), slots=[])
    _tick(w, 3)
    assert _nones(w) == 1


def _failing_selfcheck(w: World) -> None:
    w.route.refuse("route.facts")
    w.rt._core.mem.selfcheck = None


def test_a_failing_selfcheck_still_takes_the_route_once(make):
    w = _one(make)
    _failing_selfcheck(w)
    _gone(w, 1)
    _tick(w, 3)
    assert _nones(w) == 1 and w.route.route is None


def test_a_hand_switch_while_the_selfcheck_fails_arms_the_take_again(make):
    w = _one(make)
    _failing_selfcheck(w)
    _gone(w, 1)
    _tick(w)
    core = w.rt._core
    w.slot_list = [slot(2, device=902, created_at=w.clock.now().isoformat())]
    found = act_mod.cands(core)
    act_mod.switch(core, found[0], found, manual=True)
    assert w.route.route == "awg-gw2"
    _gone(w, 2)
    _tick(w)
    assert _nones(w) == 2, "маршрут, поставленный рукой, остался в образе после ухода слота"


def test_a_slot_born_before_the_switch_lock_keeps_its_route(make):
    w = _one(make)
    _gone(w, 1)
    w.slot_list = [slot(2, device=902, created_at=w.clock.now().isoformat())]
    tick_mod.unroute(w.rt._core, [])                     # состав прочитан пустым, слот заведён до замка
    assert _nones(w) == 0, "снятие легло по устаревшему составу"


def _warns(caplog) -> int:
    return len([r for r in caplog.records if r.levelno == logging.WARNING and r.name == "awgbot.agent.routing"])


def test_a_lasting_refusal_is_retried_each_tick_and_said_once_per_kind(make, caplog):
    w = _one(make)
    _gone(w, 1)
    w.route.refuse("route.active_put")
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.routing"):
        _tick(w)
        said = _warns(caplog)
        _tick(w, 2)
        assert _nones(w) == 3, "отказ снятия не повторён каждым тактом"
        assert _warns(caplog) == said, "стойкий отказ снятия сказан строкой каждым тактом"
        w.route.refuse("route.active_put", code="invalid", why="table")
        _tick(w, 2)
        assert _warns(caplog) == said + 1, "другой отказ не сказан новой строкой"
        w.route.allow("route.active_put")
        w.route.active_missed = (PolicyMiss(part="route", slot=None, why="failed"),)
        _tick(w, 3)
        assert _nones(w) == 8 and _warns(caplog) == said + 2, "неснятая часть сказана не одной строкой"
        w.route.active_missed = ()
        _tick(w)
        assert _nones(w) == 9 and w.route.route is None
        w.rt._core.mem.route_off = False                  # снятие снова нужно: тот же отказ после удачи — новая строка
        w.route.refuse("route.active_put")
        _tick(w)
        assert _nones(w) == 10 and _warns(caplog) == said + 3, "удачное снятие не сбросило память строки"


def test_the_same_refusal_after_the_route_came_back_is_said_again(make, caplog):
    w = _one(make)
    _gone(w, 1)
    w.route.refuse("route.active_put")
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.routing"):
        _tick(w)
        said = _warns(caplog)
        w.route.allow("route.active_put")
        w.slot_list = [slot(2, device=902, preferred=True, created_at=w.clock.now().isoformat())]
        w.route.alive = {2}
        _tick(w, 2)
        assert w.route.route == "awg-gw2", "новый шлюз не понёс трафик"
        _gone(w, 2)
        w.route.refuse("route.active_put")
        _tick(w)
        assert _warns(caplog) == said + 1, "тот же отказ в новом случае пустого состава не сказан"
