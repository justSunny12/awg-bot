"""Выбор несущего слота: признак «предпочтительный» решает только порядок выбора, когда несущего нет (холодный старт,
первый такт), он недоступен или уходит; несущий — записанный выбор, а не догадка по порядку.

Цена ошибки: нажатие «⭐» молча переводит трафик людей на другой шлюз через несколько минут, а экран и слово роли
шлюзам всё это время называют прежний; после общего провала связи, когда оба шлюза ожили одним тактом, трафик
уходит с несущего без причины; после перезагрузки хоста трафик ложится не на тот шлюз или никуда; уход несущего
отдаёт трафик не предпочтительному из живых.
"""
from __future__ import annotations

import pytest

from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import tick as tick_mod
from awgbot.agent.routing.store import ACTIVE

from ._make import ON, World, slot, seen

SWITCHED = "evt_regionalRouting_gateway_switched"
# окно 10 замеров, порог 50 %: недоступен с пятой неудачи в окне; резервный зонд — каждый такт
FAST = {**ON, "app.routing.failover.window_samples": 10, "app.routing.failover.min_availability": 50,
        "app.routing.failover.standby_probe_minutes": 0}


def _ticks(w: World, n: int) -> None:
    for _ in range(n):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)


def _links(w: World) -> list[str]:
    return [a["link"] for op, a in w.route.journal if op == "route.active_put"]


def _key(w: World) -> str:
    """Записанный несущий — прямым чтением ключа: `active()` ключ без строки и ключ чужой линии сглаживает."""
    return w.rt._core.store.get(ACTIVE)


def _put_key(w: World, value: str) -> None:
    w.rt._core.store.put(ACTIVE, value)


def _mark(w: World, star: int | None, *, ahead: bool = False) -> None:
    """Признак у слотов (`slots.prefer`): только запись, состав слотов тот же; `ahead` — отмеченный первым в
    перечне (выбор несущего от порядка перечня зависеть не должен)."""
    marked = [slot(int(s.id), preferred=int(s.id) == star, usable=s.usable) for s in w.slot_list]
    w.slot_list = sorted(marked, key=lambda s: not s.preferred) if ahead else marked


def _started(make, stars=(), alive=(1, 2), n=2, **kw) -> World:
    w = make(settings=dict(kw.pop("settings", FAST)), slots=[slot(i, preferred=i in stars) for i in range(1, n + 1)])
    w.route.alive = set(alive)
    w.admin(1)
    w.run_start()
    return w


# ── «⭐» трафик не переводит ──────────────────────────────────────────────────

@pytest.mark.parametrize("ahead", [False, True])
@pytest.mark.parametrize("star", [2, None])
def test_the_mark_on_a_written_carrier_moves_nothing_for_twenty_ticks(make, star, ahead):
    w = _started(make, stars=(1,))
    _ticks(w, 2)
    assert w.rt.active().slot == 1
    w.route.journal.clear()
    _mark(w, star, ahead=ahead)
    _ticks(w, 20)
    assert w.rt.active().slot == 1, "признак перевёл трафик"
    assert set(_links(w)) <= {"awg-gw1"}, "маршрут таблицы доступа ушёл в линк отмеченного"
    assert seen(w, SWITCHED) == []


@pytest.mark.parametrize("star", [2, None])
def test_the_mark_before_any_choice_moves_nothing_once_chosen(make, star):
    """Ключ пуст (холодного старта не было): признак сам ничего не пишет; первый такт выбирает, дальше — тишина."""
    w = make(settings=dict(FAST), slots=[slot(1, preferred=True), slot(2)])
    w.route.alive = {1, 2}
    w.admin(1)
    assert w.rt.active().slot is None
    _mark(w, star)
    assert w.rt.active().slot is None, "признак сам назначил несущего"
    _ticks(w, 1)
    chosen = w.rt.active().slot
    assert chosen == (star or 1)
    _mark(w, 1 if star == 2 else 2)
    _ticks(w, 20)
    assert w.rt.active().slot == chosen, "признак перевёл трафик"
    assert set(_links(w)) == {f"awg-gw{chosen}"}
    assert seen(w, SWITCHED) == []


# ── ключ записан во всех ветках ──────────────────────────────────────────────

# `puts` — вызовов маршрута: политика ставит его в первый по порядку до зондов, выбор — ещё раз, только если
# выбран другой
@pytest.mark.parametrize(("stars", "alive", "settings", "want", "puts"), [
    ((2,), {1, 2}, FAST, 2, 1),            # предпочтительный отвечает
    ((), {2}, FAST, 2, 2),                 # предпочтительного нет — первый отвечающий по номеру
    ((2,), set(), FAST, 2, 1),             # никто не отвечает — предпочтительный
    ((), set(), FAST, 1, 1),               # никто не отвечает, предпочтительного нет — первый по номеру
    ((2,), {1, 2}, {}, 2, 1),              # функция выключена — первый в порядке без зондов
    ((), {2}, {}, 1, 1),
], ids=["preferred", "none", "nobody", "nobody-no-star", "off", "off-no-star"])
def test_the_cold_start_writes_the_carrier_in_every_branch(make, stars, alive, settings, want, puts):
    w = _started(make, stars=stars, alive=alive, settings=settings)
    assert _key(w) == str(want)
    assert _links(w)[-1] == f"awg-gw{want}"
    assert len(_links(w)) == puts, "маршрут в цель политики поставлен дважды"
    if not settings:
        assert w.route.ops("route.probe") == [], "выключенная функция зондировала слоты"


@pytest.mark.parametrize(("stars", "alive", "settings", "want"), [
    ((2,), {1, 2}, FAST, 2),
    ((), {2}, FAST, 2),
    ((2,), set(), FAST, 2),
    ((), set(), FAST, 1),
    ((2,), {1, 2}, {}, 2),
    ((), {2}, {}, 1),
], ids=["preferred", "none", "nobody", "nobody-no-star", "off", "off-no-star"])
def test_the_first_tick_without_a_carrier_writes_one_without_a_word(make, stars, alive, settings, want):
    w = make(settings=dict(settings), slots=[slot(1, preferred=1 in stars), slot(2, preferred=2 in stars)])
    w.route.alive = set(alive)
    w.admin(1)
    _ticks(w, 1)
    assert _key(w) == str(want)
    assert _links(w)[-1] == f"awg-gw{want}"
    assert seen(w, SWITCHED) == [], "первый выбор сказан как переключение"
    assert w.rt.active().switched_at is None, "первый выбор потратил интервал автомата"


def test_a_tick_with_no_usable_slot_writes_no_carrier(make):
    w = make(settings=dict(FAST), slots=[slot(1, usable=False)])
    w.admin(1)
    _ticks(w, 1)
    assert w.rt.active().slot is None and _links(w) == []


# ── холодный старт: порядок ──────────────────────────────────────────────────

def _cold_again(w: World, alive: set[int]) -> None:
    w.route.alive = set(alive)
    w.route.journal.clear()
    w.boot_id = "boot-2"
    w.run_start()


@pytest.mark.parametrize(("alive", "want"), [
    ({1, 2, 3}, 3),        # предпочтительный жив — он
    ({1, 2}, 2),           # мёртв, прежний жив — прежний
    ({1}, 1),              # оба мертвы, третий жив — третий
    (set(), 3),            # никто — предпочтительный
], ids=["preferred", "saved", "third", "nobody"])
def test_the_cold_start_order_is_preferred_saved_then_by_number(make, alive, want):
    w = _started(make, n=3, alive={2})
    assert w.rt.active().slot == 2
    _mark(w, 3)
    _cold_again(w, alive)
    assert w.rt.active().slot == want


def test_the_cold_start_without_a_preferred_keeps_the_written_carrier_without_probes(make):
    w = _started(make, n=3, alive={2})
    assert w.rt.active().slot == 2
    _cold_again(w, {1, 3})
    assert w.rt.active().slot == 2
    assert w.route.ops("route.probe") == [], "записанный несущий без предпочтительного зондировался"


# ── автомат ──────────────────────────────────────────────────────────────────

def test_a_dead_carrier_hands_over_to_the_preferred_of_two_live_standbys(make):
    w = _started(make, n=3, alive={1, 2, 3})
    _ticks(w, 3)
    assert w.rt.active().slot == 1
    _mark(w, 3)
    w.route.alive = {2, 3}
    _ticks(w, 12)
    assert w.rt.active().slot == 3, "замена — не предпочтительный из живых"
    assert [(e.fields["from"]["id"], e.fields["to"]["id"]) for e in seen(w, SWITCHED)] == [(1, 3)]


@pytest.mark.parametrize(("star", "back", "want"), [
    (1, {1, 2}, 1),            # несущий ⭐ и резервный ожили вместе — остаётся
    (2, {1, 2}, 2),            # резервный ⭐ — уходит на него
    (None, {1, 2}, 1),         # без ⭐ — остаётся: без причины адрес не меняем
    (None, {2}, 2),            # несущий не ожил — уходит на резервный
], ids=["carrier-star", "standby-star", "no-star", "carrier-dead"])
def test_both_back_in_one_tick(make, star, back, want):
    w = _started(make)
    _ticks(w, 3)
    assert w.rt.active().slot == 1
    _mark(w, star)
    w.route.alive = set()
    _ticks(w, 6)                       # окно несущего помнит шесть неудач — он недоступен
    assert w.rt.active().slot == 1, "переключение без живого кандидата"
    w.route.alive = set(back)
    _ticks(w, 3)                       # оба набрали серию одним тактом, окно несущего ещё помнит провал
    assert w.rt.active().slot == want
    _ticks(w, 6)
    assert w.rt.active().slot == want, "решение такта перерешено следующими"
    moves = [(e.fields["from"]["id"], e.fields["to"]["id"]) for e in seen(w, SWITCHED)]
    assert moves == ([] if want == 1 else [(1, 2)])


# ── уход несущего ────────────────────────────────────────────────────────────

def test_release_of_the_carrier_goes_to_the_preferred_of_the_available(make):
    w = _started(make, n=3, alive={1, 2, 3})
    _ticks(w, 3)
    assert w.rt.active().slot == 1
    _mark(w, 3)
    w.rt.release(1)
    assert w.rt.active().slot == 3
    assert w.route.route == "awg-gw3"


def test_release_of_the_carrier_skips_an_unavailable_preferred(make):
    w = _started(make, n=3, alive={1, 2, 3})
    _ticks(w, 3)
    _mark(w, 3)
    w.route.alive = {1, 2}
    _ticks(w, 6)
    w.rt.release(1)
    assert w.rt.active().slot == 2, "уход отдал трафик недоступному предпочтительному"


def test_release_of_a_carrier_of_the_other_line_goes_to_the_first_ranked(make):
    w = make(settings=dict(FAST), slots=[slot(1, usable=False), slot(2), slot(3, preferred=True)])
    w.route.alive = {2, 3}
    w.admin(1)
    _put_key(w, "1")
    w.rt.release(1)
    assert _key(w) == "3" and w.route.route == "awg-gw3"


def test_release_of_the_only_carrier_of_the_other_line_empties_the_key(make):
    w = make(settings=dict(FAST), slots=[slot(1, usable=False)])
    w.admin(1)
    _put_key(w, "1")
    w.rt.release(1)
    assert _key(w) == ""


# ── долг маршрута ────────────────────────────────────────────────────────────

def _tick_ops(w: World) -> list[str]:
    w.route.journal.clear()
    _ticks(w, 1)
    return [op for op, _a in w.route.journal]


def _owed_tick(w: World, *, alone: bool = True) -> None:
    """Такт с долгом маршрута: до зондов — ровно один вызов маршрута; `alone` — и за весь такт один (без
    страховочной политики: вердикт несущего не сменился)."""
    ops = _tick_ops(w)
    puts = [i for i, op in enumerate(ops) if op == "route.active_put"]
    probes = [i for i, op in enumerate(ops) if op == "route.probe"]
    assert probes and len([i for i in puts if i < probes[0]]) == 1, ops
    if alone:
        assert len(puts) == 1, ops


@pytest.mark.parametrize("refused", [1, 2])
def test_a_refused_route_of_the_chosen_carrier_switches_nothing(make, refused):
    """Маршрут выбранного не встал: зонд несущего без маршрута — не замер шлюза."""
    w = make(settings=dict(FAST), slots=[slot(1, preferred=True), slot(2)])
    w.route.alive = {1, 2}
    w.admin(1)
    w.route.refuse("route.active_put")
    _ticks(w, refused)
    w.route.allow("route.active_put")
    _ticks(w, 10)
    assert seen(w, SWITCHED) == [], "отказ маршрута обернулся переключением"
    assert _key(w) == "1" and w.route.route == "awg-gw1"


def test_while_the_route_of_the_chosen_is_owed_it_goes_once_per_tick_before_the_probes(make):
    w = make(settings=dict(FAST), slots=[slot(1, preferred=True), slot(2)])
    w.route.alive = {1, 2}
    w.admin(1)
    w.route.refuse("route.active_put")
    _ticks(w, 1)
    _owed_tick(w, alone=False)                         # вердикт несущего сменился — страховочная политика
    _owed_tick(w)
    w.route.allow("route.active_put")
    _owed_tick(w, alone=False)                         # долг отдан; вердикт сменился — страховочная политика
    assert "route.active_put" not in _tick_ops(w), "долг отдан, а маршрут ставится снова"


def test_after_a_refused_switch_the_route_is_owed_before_the_probes(make):
    w = _started(make)
    _ticks(w, 3)
    w.route.alive = {2}
    w.route.refuse("route.active_put")
    for _ in range(12):
        _ticks(w, 1)
        if _key(w) == "2":
            break
    assert _key(w) == "2" and w.route.route == "awg-gw1"
    w.route.shaking = {1}                              # линк резервного жив: зондируется каждый такт
    _owed_tick(w, alone=False)
    _owed_tick(w)


def test_a_route_refused_by_the_first_policy_is_owed_before_the_probes(make):
    w = _started(make)
    w.route.refuse("route.active_put")
    _ticks(w, 1)
    _owed_tick(w)


def test_a_settled_tick_puts_no_route(make):
    w = _started(make)
    _ticks(w, 3)
    assert "route.active_put" not in _tick_ops(w)


# ── ключ не из выбора ────────────────────────────────────────────────────────

@pytest.mark.parametrize("star", [2, None])
def test_the_cold_start_leaves_a_carrier_of_the_other_line_to_the_tick(make, star):
    w = make(settings=dict(FAST), slots=[slot(1, usable=False), slot(2, preferred=star == 2)])
    w.route.alive = {2}
    w.admin(1)
    _put_key(w, "1")
    w.run_start()
    assert w.route.ops("route.probe") == [] and _links(w) == []
    assert _key(w) == "1"
    _ticks(w, 3)                                       # замене нужна серия хороших
    assert _key(w) == "2" and w.route.route == "awg-gw2"
    assert [e.fields["reason"] for e in seen(w, SWITCHED)] == ["line"]


def test_the_cold_start_treats_a_key_without_a_row_as_empty(make):
    w = make(settings=dict(FAST), slots=[slot(1), slot(2)])
    w.route.alive = {2}
    w.admin(1)
    _put_key(w, "9")
    w.run_start()
    assert w.route.ops("route.probe") != [], "ключ без строки сочтён записанным несущим"
    assert _key(w) == "2" and w.route.route == "awg-gw2"


def test_a_key_emptied_during_the_probes_is_not_written_back(make, monkeypatch):
    """Снят последний слот, пока шли зонды: строка уходит позже ключа, такт видит прежний состав."""
    w = _started(make, n=1, alive={1})
    _ticks(w, 2)
    core = w.rt._core
    probe_all = tick_mod.probes.all_slots

    def removed(c, found, act):
        got = probe_all(c, found, act)
        act_mod.release(core, 1)
        w.slot_list = []
        return got
    monkeypatch.setattr(tick_mod.probes, "all_slots", removed)
    w.route.journal.clear()
    _ticks(w, 1)
    assert _key(w) == "", "такт записал несущего снятого слота"
    assert _links(w) == []


@pytest.mark.parametrize("replacing", [False, True])
def test_a_key_without_a_row_chooses_without_a_switch(make, replacing):
    """Ключ называет слот, которого нет (после слияния копии): выбор ⭐ — не переключение, даже если окно ⭐
    помнит провал резервным."""
    w = make(settings=dict(FAST), slots=[slot(1, preferred=True, replacing=replacing), slot(2)])
    w.route.alive = {2}
    w.admin(1)
    w.run_start()
    _ticks(w, 7)
    assert _key(w) == "2"
    w.route.alive = {1, 2}
    _put_key(w, "9")
    _ticks(w, 1)
    chosen = 2 if replacing else 1                     # слот в замене не меряется и в порядке последний
    assert _key(w) == str(chosen) and w.route.route == f"awg-gw{chosen}"
    assert seen(w, SWITCHED) == [], "выбор сказан как переключение"
    assert w.rt.active().switched_at is None, "выбор потратил интервал автомата"
    if not replacing:                                  # уходящий слот автомат уводит следующими тактами
        _ticks(w, 6)
        assert _key(w) == "1" and w.route.route == "awg-gw1"
        assert seen(w, SWITCHED) == []
