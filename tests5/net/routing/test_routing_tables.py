"""Таблицы ушедших слотов в образе службы хоста снимает такт — по факту «номера в составе нет», каким бы путём
строка ни ушла; образ читается один раз за жизнь процесса.

Цена ошибки: таблица и правило слота, ушедшего без `release` (откат нового слота, слияние копии), остаются в
образе навсегда — служба хоста каждую минуту пытается поставить маршрут в снятый линк; `release`, после которого
снятие линка не удалось, оставляет живой слот без таблицы — зонд резервного уходит основной таблицей.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots.model import SlotRoute

from ._make import ON, World, slot, two
from ._run import one as _one
from ._run import tick as _tick


def _drops(w: World) -> list[int]:
    return [int(a["slot"]) for op, a in w.route.journal if op == "route.slot_drop"]


def _states(w: World) -> int:
    return len(w.route.ops("route.policy_state"))


def _leave(w: World, n: int) -> None:
    """Строка слота ушла без `release`."""
    w.slot_list = [s for s in w.slot_list if s.id != n]
    w.route.alive.discard(n)


@pytest.mark.parametrize("case", ["standby", "carrier_of_two", "last"])
def test_a_slot_gone_without_release_has_its_table_dropped_once(make, case):
    w = _one(make) if case == "last" else two(make)
    gone = 2 if case == "standby" else 1
    w.route.journal.clear()
    _leave(w, gone)
    _tick(w)
    assert _drops(w) == [gone] and gone not in w.route.slot_routes
    _tick(w, 3)
    assert _drops(w) == [gone], "снятая таблица снимается снова"


def test_a_residue_from_a_former_life_is_dropped_by_one_image_read(make):
    w = two(make)
    w.slot_list = [slot(1, preferred=True)]
    w.restart()
    w.route.journal.clear()
    _tick(w)
    assert (_states(w), _drops(w)) == (1, [2]) and 2 not in w.route.slot_routes
    w.route.journal.clear()
    _tick(w, 20)
    assert (_states(w), _drops(w)) == (0, [])


def test_an_unread_image_drops_nothing_and_is_asked_again(make):
    w = two(make)
    w.slot_list = [slot(1, preferred=True)]
    w.restart()
    w.route.refuse("route.policy_state")
    w.route.journal.clear()
    _tick(w)
    assert _drops(w) == [] and 2 in w.route.slot_routes
    w.route.allow("route.policy_state")
    _tick(w)
    assert _drops(w) == [2] and 2 not in w.route.slot_routes


def test_a_refused_drop_is_repeated_until_it_passes(make):
    w = two(make)
    w.route.journal.clear()
    w.route.refuse("route.slot_drop")
    _leave(w, 2)
    _tick(w, 2)
    assert _drops(w) == [2, 2] and 2 in w.route.slot_routes
    w.route.allow("route.slot_drop")
    _tick(w)
    assert 2 not in w.route.slot_routes
    w.route.journal.clear()
    _tick(w, 2)
    assert _drops(w) == []


def test_release_leaves_the_table_until_the_commit_and_the_tick_drops_it(make):
    """Снятие линка после `release` не удалось — слот на месте, его таблица тоже."""
    w = two(make)
    w.route.journal.clear()
    w.rt.release(2)
    assert 2 in w.route.slot_routes and _drops(w) == []
    _tick(w)
    assert _drops(w) == [], "таблица живого слота снята"
    w.serves("Traffic").forget(2)
    _leave(w, 2)
    _tick(w)
    assert _drops(w) == [2]


def test_a_number_back_in_the_composition_before_the_tick_is_not_dropped(make):
    w = two(make)
    w.route.journal.clear()
    _leave(w, 2)
    w.slot_list = w.slot_list + [slot(2, device=902, created_at=w.clock.now().isoformat())]
    _tick(w, 2)
    assert _drops(w) == [] and 2 in w.route.slot_routes


def test_a_policy_put_for_a_gone_row_is_dropped_by_the_next_tick(make):
    w = two(make)
    w.route.journal.clear()
    w.serves("Policy").put(SlotRoute(slot=3, link="awg-gw3"))
    assert 3 in w.route.slot_routes
    _tick(w)
    assert _drops(w) == [3] and 3 not in w.route.slot_routes


def test_a_failing_selfcheck_still_drops_the_table_of_a_gone_slot(make):
    w = two(make)
    w.route.refuse("route.facts")
    w.rt._core.mem.selfcheck = None
    _leave(w, 2)
    w.route.journal.clear()
    _tick(w)
    assert w.route.ops("route.probe") == [], "самопроверка не прошла, а такт зондирует"
    assert _drops(w) == [2]


def test_without_the_base_link_the_tick_calls_nothing(make):
    w = make(settings=dict(ON), slots=[slot(1, preferred=True)], base_link=None)
    w.route.alive = {1}
    w.route.slot_routes[2] = "awg-gw2"
    w.route.journal.clear()
    _tick(w, 2)
    assert w.route.journal == []


def test_a_put_landing_during_the_drop_is_dropped_again_by_the_next_tick(make, monkeypatch):
    """Постановка таблицы по устаревшему чтению состава легла у службы хоста после снятия, а отметка в памяти —
    до того, как такт вычеркнул номер."""
    w = two(make)
    c = w.rt._core
    _leave(w, 2)
    drop = c.host.slot_drop

    def racing(table, n):
        got = drop(table, n)
        w.serves("Policy").put(SlotRoute(slot=2, link="awg-gw2"))
        return got
    monkeypatch.setattr(c.host, "slot_drop", racing)
    _tick(w)
    monkeypatch.setattr(c.host, "slot_drop", drop)
    assert 2 in w.route.slot_routes, "стенд не тот: постановка не легла после снятия"
    _tick(w)
    assert 2 not in w.route.slot_routes and 2 not in c.mem.tables, "таблица ушедшего слота осталась навсегда"


def test_a_put_during_the_first_image_read_is_not_lost(make):
    w = two(make)
    w.restart()
    read = w.route._logged("route.policy_state", w.route._policy)

    def reading(**a):
        got = read(**a)
        w.serves("Policy").put(SlotRoute(slot=3, link="awg-gw3"))
        return got
    w.route.host._script.reset("route.policy_state")
    w.route.host.answer_with("route.policy_state", reading)
    _tick(w, 2)
    assert 3 not in w.route.slot_routes, "постановка за время первого чтения образа потеряна"


def test_a_number_known_only_from_the_composition_is_dropped_when_it_leaves(make):
    w = _one(make)
    w.slot_list = w.slot_list + [slot(2)]
    w.route.alive.add(2)
    _tick(w)
    w.route.journal.clear()
    _leave(w, 2)
    _tick(w)
    assert _drops(w) == [2]
