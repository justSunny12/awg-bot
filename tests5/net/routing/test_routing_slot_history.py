"""История слота у маршрутизации — паре «номер, момент заведения строки слота»: снятие слота во время такта
живости, уход слота без перекладки трафика, новый шлюз под прежним номером.

Снятие слота стенд ведёт двумя шагами, как слоты: `release` уводит трафик, затем коммит снятия — порт
`slots.Traffic.forget` в его транзакции и строки слота больше нет в составе.

Цена ошибки: новый шлюз под номером снятого наследует кэш зонда и серию прежнего — минутами «в порядке» без
единого своего зонда, и трафик ложится на шлюз, через который наружу не пройти; снятый последний несущий
записывается обратно и на такт включает маркировку; ключ несущего и удержание называют слот, которого нет;
ручное переключение посреди зонда резервного срывает такт.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import tick as tick_mod
from awgbot.agent.routing.store import ACTIVE, HOLD

from ._make import ON, World, slot, two

LIVE = "routing.liveness"
SPARSE = {"app.routing.failover.standby_probe_minutes": 5}     # резервный — редким зондом, между ними кэш


def _rows(w: World) -> list[int]:
    got = w.rt._core.store._q("SELECT slot_id FROM routing_slot ORDER BY slot_id").fetchall()
    return [int(r[0]) for r in got]


def _commit(w: World, n: int) -> None:
    """Коммит снятия слота: порт в транзакции слотов, строки слота в составе больше нет."""
    w.serves("Traffic").forget(n)
    w.slot_list = [s for s in w.slot_list if s.id != n]


def _gone(w: World, n: int) -> None:
    w.rt.release(n)
    _commit(w, n)


def _tick(w: World, k: int = 1) -> None:
    for _ in range(k):
        w.clock.shift(seconds=31)
        w.tick(LIVE)


def _after_probes(w: World, monkeypatch: Any, fn: Callable[[], None]) -> None:
    """Такт, в котором `fn` ложится после замеров, до замка переключения."""
    probe_all = tick_mod.probes.all_slots

    def run(c: Any, found: Any, act: Any) -> Any:
        got = probe_all(c, found, act)
        fn()
        return got
    monkeypatch.setattr(tick_mod.probes, "all_slots", run)
    _tick(w)
    monkeypatch.setattr(tick_mod.probes, "all_slots", probe_all)


def _probes(w: World, n: int) -> int:
    return sum(1 for op, a in w.route.journal if op == "route.probe" and a["mark"] == 1 << n)


def _newcomer(w: World, n: int, *, alive: bool) -> None:
    """Новый шлюз под номером `n`: своя строка слота (заведена сейчас), линк жив; наружу — по `alive`."""
    if alive:
        w.route.alive.add(n)
    else:
        w.route.alive.discard(n)
    w.route.shaking = {n}
    w.slot_list = w.slot_list + [slot(n, device=900 + n, created_at=w.clock.now().isoformat())]


def _one(make: Callable[..., World]) -> World:
    w = make(settings=dict(ON), slots=[slot(1, preferred=True)])
    w.route.alive = {1}
    w.admin(1)
    w.run_start()
    _tick(w, 3)
    return w


# ── снятие во время такта ────────────────────────────────────────────────────

def test_a_standby_removed_during_its_probe_leaves_nothing_to_a_newcomer_of_its_number(make):
    w = make(settings={**ON, **SPARSE}, slots=[slot(1, preferred=True), slot(2)])
    w.route.alive = {1, 2}
    w.admin(1)
    w.run_start()
    fired: list[int] = []
    probe = w.route._logged("route.probe", w.route._probe)

    def removing(**a: Any) -> Any:
        if a["mark"] == 1 << 2 and not fired:
            fired.append(1)
            _gone(w, 2)
        return probe(**a)
    w.route.host._script.reset("route.probe")
    w.route.host.answer_with("route.probe", removing)
    _tick(w)
    assert fired and _rows(w) == [1], "такт записал строку слота, снятого во время его зонда"
    _newcomer(w, 2, alive=False)
    w.route.journal.clear()
    _tick(w)
    assert _probes(w, 2) >= 1, "новый шлюз под прежним номером судится кэшем зонда прежнего"
    got = w.rt.slot(2)
    assert got.verdict != "ok" and got.up_streak == 0


def test_a_slot_removed_after_the_probes_leaves_no_row_and_a_newcomer_starts_from_zero(make, monkeypatch):
    w = two(make)
    _after_probes(w, monkeypatch, lambda: _gone(w, 2))
    assert _rows(w) == [1], "такт записал строку снятого слота"
    _tick(w)
    assert 2 not in w.rt._core.mem.slots, "память снятого слота пережила такт без него"
    _newcomer(w, 2, alive=True)
    _tick(w)
    assert w.rt.slot(2).up_streak == 1, "новый шлюз унаследовал серию прежнего"


def test_the_last_carrier_removed_after_the_probes_stays_removed(make, monkeypatch):
    w = _one(make)

    def gone() -> None:
        _gone(w, 1)
        w.route.journal.clear()
    _after_probes(w, monkeypatch, gone)
    core = w.rt._core
    assert core.store.get(ACTIVE) == "" and _rows(w) == [], "такт записал снятый последний слот обратно"
    assert "route.active_put" not in w.route.ops() and w.route.hooks == ()
    _tick(w)
    assert core.store.get(ACTIVE) == "" and _rows(w) == [] and w.route.hooks == ()


def test_a_tick_between_the_release_and_the_commit_leaves_nothing_after_the_commit(make):
    w = _one(make)
    w.rt.release(1)
    _tick(w)                                            # строка слота ещё есть: такт решает по ней честно
    _commit(w, 1)
    core = w.rt._core
    assert core.store.get(ACTIVE) == "" and core.store.get(HOLD) == "" and _rows(w) == []


def test_the_carrier_of_two_removed_after_the_probes_hands_over_and_leaves_no_trace(make, monkeypatch):
    w = two(make)
    _after_probes(w, monkeypatch, lambda: _gone(w, 1))
    assert w.rt.active().slot == 2 and w.route.route == "awg-gw2"
    assert _rows(w) == [2], "такт записал строку снятого несущего"
    _tick(w)
    assert 1 not in w.rt._core.mem.slots


def test_a_manual_switch_between_the_standby_probe_and_its_handshake_read_keeps_the_tick(make):
    w = two(make)
    core = w.rt._core
    fired: list[int] = []

    def reading(slot: Any) -> Any:
        if int(slot) == 2 and not fired:
            fired.append(1)
            found = act_mod.cands(core)
            act_mod.switch(core, next(g for g in found if g.slot == 2), found, manual=True)
        return w._link_state(slot)
    w.slots._script.reset("link_state")
    w.slots.answer_with("link_state", reading)
    before = core.mem.tick
    _tick(w)
    assert fired and core.mem.tick == before + 1, "такт сорвался"
    assert core.mem.verdicts.get(2) == "ok", "вердикт резервного — не замеренный"


# ── уход и рождение строки слота ─────────────────────────────────────────────

def test_a_slot_gone_without_release_takes_its_row_key_and_hold_and_the_tick_chooses_again(make):
    w = two(make)
    core = w.rt._core
    core.store.put(HOLD, "1")
    _commit(w, 1)
    assert core.store.get(ACTIVE) == "" and core.store.get(HOLD) == "" and _rows(w) == [2]
    _tick(w)
    assert w.rt.active().slot == 2 and w.route.route == "awg-gw2"


def test_the_last_slot_gone_without_release_dims_the_marking_at_the_next_tick(make):
    w = _one(make)
    assert w.route.hooks != ()
    _commit(w, 1)
    _tick(w)
    assert w.route.hooks == () and w.rt._core.store.get(ACTIVE) == ""


def test_forget_clears_a_former_holder_and_does_not_wait_for_the_switch_lock(make):
    w = two(make)
    core = w.rt._core
    core.store.put(ACTIVE, "2")
    core.store.put(HOLD, "2")
    held, done = threading.Event(), threading.Event()

    def holder() -> None:
        with core.switch:
            held.set()
            done.wait(10)
    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(10)
    try:
        w.serves("Traffic").forget(2)
    finally:
        done.set()
        t.join()
    assert core.store.get(ACTIVE) == "" and core.store.get(HOLD) == "" and _rows(w) == [1]


def test_forget_leaves_the_keys_of_other_slots(make):
    w = two(make)
    core = w.rt._core
    core.store.put(HOLD, "1")
    w.serves("Traffic").forget(2)
    assert core.store.get(ACTIVE) == "1" and core.store.get(HOLD) == "1" and _rows(w) == [1]


# ── поколение в памяти ───────────────────────────────────────────────────────

def test_a_newcomer_under_a_known_number_is_unknown_until_it_is_probed_itself(make):
    w = two(make, settings=SPARSE)
    w.slot_list = [slot(1, preferred=True)]
    _newcomer(w, 2, alive=False)
    assert w.rt.slot(2).standing == "unknown", "новый шлюз показан окном прежнего"
    w.route.journal.clear()
    _tick(w)
    assert _probes(w, 2) >= 1 and w.rt.slot(2).verdict == "path"


def test_release_alone_keeps_the_series_and_the_window_of_the_slot(make):
    """Отказ шага после перекладки (линк не снят) оставляет слот на месте — с его историей."""
    w = two(make)
    before = w.rt.slot(2)
    w.rt.release(2)
    assert w.rt.slot(2) == before


def test_a_slot_turned_replacing_during_the_probes_is_judged_unavailable(make, monkeypatch):
    w = two(make)

    def turned() -> None:
        w.slot_list = [slot(1, preferred=True), slot(2, replacing=True)]
    _after_probes(w, monkeypatch, turned)
    assert w.rt.slot(2).down_since is not None, "решение такта — по признакам слота до зондов"
