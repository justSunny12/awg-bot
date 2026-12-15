"""Замечания при запуске о шлюзах РФ-доступа: замер сейчас, данные к словам — вердикт несущего, имена слотов и
несущего, одна строка, когда не проходит ни один из двух и более слотов.

Цена ошибки: администратор читает «шлюз не отвечает» про шлюз, который отвечает, а наружу не пускает, и чинит не
то; про резервный не сказано, через какой шлюз идёт трафик; при двух мёртвых шлюзах — две строки вместо одной о
том, что РФ-доступа нет; вместо имени шлюза — номер.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.routing.remarks import NAME_MAX

from ._make import ON, World, slot, two

GW = ("all_down", "active_down", "standby_down")


def _gw(w: World) -> list[tuple[str, dict[str, object]]]:
    return [(r.code, dict(r.data)) for r in w.built.remarks() if r.code in GW]


def test_a_silent_carrier_is_down_with_its_name(make):
    w = two(make)
    w.route.alive = {2}
    assert _gw(w) == [("active_down", {"slot": 1, "name": "gw1", "verdict": "down"})]


def test_a_carrier_answering_without_a_way_out_is_path(make):
    w = two(make)
    w.route.alive, w.route.shaking = {2}, {1}
    assert _gw(w) == [("active_down", {"slot": 1, "name": "gw1", "verdict": "path"})]


def test_a_silent_standby_names_the_carrier(make):
    w = two(make)
    w.route.alive = {1}
    assert _gw(w) == [("standby_down", {"slot": 2, "name": "gw2", "active": "gw1"})]


def test_all_slots_down_is_one_remark_with_every_name(make):
    w = two(make)
    w.route.alive = set()
    assert _gw(w) == [("all_down", {"names": "gw1\ngw2"})]


def test_a_single_dead_slot_is_not_all_down(make):
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1}
    w.admin(1)
    w.run_start()
    for _ in range(4):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    w.route.alive = set()
    assert [code for code, _ in _gw(w)] == ["active_down"]


def three(make, *, carrier: int = 1) -> World:
    w = make(settings=dict(ON), slots=[slot(n) for n in (1, 2, 3)])
    w.route.alive = {carrier}                          # холодный старт берёт первого отвечающего
    w.admin(1)
    w.run_start()
    w.route.alive = {1, 2, 3}
    for _ in range(4):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    return w


def test_two_dead_of_three_are_lines_not_all_down(make):
    w = three(make)
    w.route.alive = {2}
    assert [(code, d["slot"]) for code, d in _gw(w)] == [("active_down", 1), ("standby_down", 3)]


def test_gateway_lines_go_by_slot_number_with_the_carrier_among_them(make):
    w = three(make, carrier=2)
    w.route.alive = {3}
    got = [r for r in w.built.remarks() if r.code in GW]
    assert [(r.code, r.data["slot"]) for r in got] == [("standby_down", 1), ("active_down", 2)]
    assert sorted(got, key=lambda r: r.rank) == got, "место строки ставит несущего выше резервных"


def test_a_standby_in_replacement_counts_as_down_for_all_down(make):
    """Линк в карантине наружу не пускает: несущий лежит — РФ-доступа нет, хоть резервный и не зондировался."""
    w = two(make)
    w.slot_list = [slot(s.id, replacing=s.id == 2) for s in w.slot_list]
    w.route.alive = {2}
    assert _gw(w) == [("all_down", {"names": "gw1\ngw2"})]
    w.route.alive = {1, 2}
    assert _gw(w) == [("standby_down", {"slot": 2, "name": "gw2", "active": "gw1"})], \
        "резервный в замене не назван недоступным"


def test_the_name_is_as_screens_show_it_and_capped(make):
    w = two(make)
    w.route.alive = {2}
    w.slot_list = [replace(s, name="Дача", label="DUMMY") if s.id == 1 else s for s in w.slot_list]
    assert _gw(w)[0][1]["name"] == "Дача (DUMMY)"
    w.slot_list = [replace(s, name="я" * 200) if s.id == 1 else s for s in w.slot_list]
    assert _gw(w)[0][1]["name"] == "я" * NAME_MAX
