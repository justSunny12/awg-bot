"""Слот в замене устройства истории не ведёт: не зондируется, замера и серии нет, после `hello` новым ключом —
с чистого листа; в порядке выбора он последний. Резервный зондируется только при живом рукопожатии.

Часы стенда и монотонные часы модуля идут вместе (такт — 31 с), сдвиг срока зонда резервного снят: срок кэша —
ровно `standby_probe_minutes`.

Цена ошибки: новая установка в слоте минутами «в порядке» и «стабильно жива» по кэшу зонда прежней, автомат
перекладывает трафик пользователей на шлюз, через который наружу не пройти, и включает маркировку; линк в
карантине зондируется каждый такт; «первый в порядке» без ответов ложится на слот в замене; кэш до обрыва связи
судит шлюз после перезагрузки.
"""
from __future__ import annotations

from typing import Any, Callable

import pytest

from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.store import ACTIVE
from awgbot.proto.errors import ApiError

from ._make import FWMARK, ON, World, seen, slot
from ._run import after_probes

LIVE = "routing.liveness"
SPARSE = {"app.routing.failover.standby_probe_minutes": 5}
SWITCHED, DOWN = "evt_regionalRouting_gateway_switched", "evt_regionalRouting_unavailable"
STANDBY_DOWN, STANDBY_UP = "evt_regionalRouting_standby_down", "evt_regionalRouting_standby_up"


class Run:
    def __init__(self, make: Callable[..., World], slots: list[Any] | None = None, alive: tuple[int, ...] = (1, 2),
                 settings: dict[str, object] | None = None) -> None:
        self.w = make(settings={**ON, **SPARSE, **(settings or {})},
                      slots=slots or [slot(1, preferred=True), slot(2)])
        self.w.route.alive = set(alive)
        self.w.admin(1)
        self.w.run_start()
        self.c = self.w.rt._core
        self.mono = [1000.0]
        self.c.monotonic = lambda: self.mono[0]
        self.c.spread = lambda x: x

    def tick(self, k: int = 1) -> None:
        for _ in range(k):
            self.w.tick(LIVE)
            self.w.clock.shift(seconds=31)
            self.mono[0] += 31

    def probes(self, n: int) -> int:
        mark = FWMARK if n == 0 else 1 << n
        return sum(1 for op, a in self.w.route.journal if op == "route.probe" and a["mark"] == mark)

    def put(self, n: int, *, replacing: bool) -> None:
        self.w.slot_list = [slot(s.id, preferred=s.preferred, replacing=replacing) if s.id == n else s
                            for s in self.w.slot_list]

    def fresh_ok(self, n: int) -> None:
        """Зонд резервного прежней установки — этим тактом, «в порядке»."""
        self.c.mem.slots[n].standby_next = 0.0
        self.tick()
        assert self.c.mem.slots[n].standby_last == "ok"

    def window(self, n: int) -> list[bool]:
        return list(self.c.mem.slots[n].window)

    def up(self, n: int) -> int:
        return int(self.c.store.slot(n).up)


def _replace(r: Run, n: int, *, dark: int, shaking: int, carrier_dies: bool = False) -> None:
    """Команда замены выдана: прежняя установка отключена; `dark` тактов без рукопожатия, `shaking` — новая
    установка на ключах токена (рукопожатие есть, наружу нет). Признак замены остаётся."""
    r.put(n, replacing=True)
    r.w.route.alive.discard(n)
    r.w.route.shaking.discard(n)
    if carrier_dies:
        r.w.route.alive.discard(1)
    r.tick(dark)
    r.w.route.shaking.add(n)
    r.tick(shaking)


def _after_probes(r: Run, monkeypatch: Any, fn: Callable[[], None]) -> None:
    after_probes(monkeypatch, fn, r.tick)


def _to(r: Run, link: str) -> list[Any]:
    return [a for op, a in r.w.route.journal if op == "route.active_put" and a["link"] == link]


# ── замена резервного ────────────────────────────────────────────────────────

def test_a_standby_in_replacement_is_not_probed_and_starts_from_zero_after_linked(make):
    r = Run(make)
    r.tick(3)
    r.fresh_ok(2)
    r.w.route.journal.clear()
    r.put(2, replacing=True)
    r.w.route.alive.discard(2)
    for k in range(5):
        if k == 3:
            r.w.route.shaking.add(2)
        r.tick()
        assert 2 not in r.c.mem.verdicts, "слот в замене судится замером"
        assert (r.up(2), r.window(2)) == (0, []), "слот в замене ведёт историю"
        assert r.w.rt.slot(2).standing == "unavailable"
    assert r.probes(2) == 0, "линк в карантине зондируется"
    r.put(2, replacing=False)
    r.tick()
    assert r.probes(2) >= 1, "новая установка судится кэшем зонда прежней"
    got = r.w.rt.slot(2)
    assert got.verdict != "ok" and got.up_streak == 0


@pytest.mark.parametrize("dark", [3, 6])
def test_a_carrier_down_during_a_replacement_does_not_go_to_the_new_install(make, dark):
    r = Run(make)
    r.tick(3)
    r.fresh_ok(2)
    r.w.route.journal.clear()
    r.w.events("routing").clear()
    _replace(r, 2, dark=dark, shaking=2, carrier_dies=True)
    r.put(2, replacing=False)
    r.tick(5)
    assert r.c.store.get(ACTIVE) == "1", "трафик лёг на шлюз, через который наружу не пройти"
    assert _to(r, "awg-gw2") == [] and seen(r.w, SWITCHED) == []


def test_a_handshake_during_the_replacement_builds_no_series(make):
    r = Run(make)
    r.tick(3)
    r.fresh_ok(2)
    r.w.events("routing").clear()
    _replace(r, 2, dark=3, shaking=4, carrier_dies=True)
    assert r.up(2) == 0 and r.c.store.get(ACTIVE) == "1"
    assert seen(r.w, SWITCHED) == []


def test_a_passing_new_install_builds_its_own_series_and_is_said_back_once(make):
    r = Run(make)
    r.tick(3)
    r.w.route.alive.discard(2)
    r.tick(12)
    assert len(seen(r.w, STANDBY_DOWN)) == 1, "резервный не сказан молчащим — стенд не тот"
    _replace(r, 2, dark=1, shaking=1)
    r.put(2, replacing=False)
    r.w.route.alive.add(2)
    r.tick(3)
    assert r.up(2) == 3
    assert len(seen(r.w, STANDBY_UP)) == 1
    r.w.route.alive.discard(1)
    r.tick(6)
    assert r.c.store.get(ACTIVE) == "2", "ожившая новая установка — не цель автомата"


def test_a_long_standby_replacement_is_not_said_down(make):
    r = Run(make)
    r.tick(3)
    r.w.events("routing").clear()
    _replace(r, 2, dark=12, shaking=0)
    assert seen(r.w, STANDBY_DOWN) == []


@pytest.mark.parametrize("dark,shaking", [(1, 0), (0, 1), (4, 2)])
def test_a_carrier_in_replacement_is_not_probed_dims_and_is_said_gateway_down_once(make, dark, shaking):
    """Первый такт после выдачи команды — рукопожатия нет; рукопожатие свежее (новое устройство на ключах токена) —
    вердикт тот же: замер в карантине — не замер."""
    r = Run(make, slots=[slot(1, preferred=True)], alive=(1,))
    r.tick(3)
    assert r.w.route.hooks != ()
    r.w.route.journal.clear()
    r.w.events("routing").clear()
    _replace(r, 1, dark=dark, shaking=shaking)
    assert r.probes(0) == 0 and r.probes(1) == 0, "линк в карантине зондируется"
    assert r.w.route.hooks == ()
    assert [e.variant for e in seen(r.w, DOWN)] == ["gateway_down"]


def test_leaving_a_carrier_in_replacement_for_a_ready_target_is_a_switch_for_down(make):
    r = Run(make)
    r.tick(3)
    r.w.events("routing").clear()
    r.put(1, replacing=True)
    r.tick(3)
    assert r.c.store.get(ACTIVE) == "2"
    assert [e.fields["reason"] for e in seen(r.w, SWITCHED)] == ["down"]


# ── замена посреди зондов ────────────────────────────────────────────────────

def test_a_replacement_begun_during_the_probes_throws_the_probe_away(make, monkeypatch):
    r = Run(make)
    r.tick(3)
    _after_probes(r, monkeypatch, lambda: r.put(2, replacing=True))
    m = r.c.mem.slots[2]
    assert (m.standby_last, m.window, r.up(2)) == (None, [], 0)
    assert 2 not in r.c.mem.verdicts


def test_a_replacement_ended_during_the_probes_is_unknown_for_the_tick(make, monkeypatch):
    r = Run(make)
    r.tick(3)
    r.put(2, replacing=True)
    r.tick()
    _after_probes(r, monkeypatch, lambda: r.put(2, replacing=False))
    assert (r.window(2), r.up(2)) == ([], 0), "такт без замера записал провал"


def test_a_carrier_whose_replacement_ended_during_the_probes_stays_the_carrier(make, monkeypatch):
    r = Run(make, slots=[slot(1, preferred=True)], alive=(1,))
    r.tick(3)
    r.put(1, replacing=True)
    r.tick()
    r.w.route.journal.clear()
    _after_probes(r, monkeypatch, lambda: r.put(1, replacing=False))
    assert r.c.store.get(ACTIVE) == "1" and r.window(1) == []
    assert _to(r, "awg-gw1") == [], "несущий выбран заново"


def test_a_cancelled_replacement_probes_the_slot_itself_at_once(make):
    r = Run(make)
    r.tick(3)
    r.fresh_ok(2)
    r.put(2, replacing=True)
    r.tick()
    r.put(2, replacing=False)
    r.w.route.journal.clear()
    r.tick()
    assert r.probes(2) >= 1, "после замены — кэш зонда до неё"


# ── порядок выбора ───────────────────────────────────────────────────────────

def _c(n: int, *, preferred: bool = False, replacing: bool = False) -> Cand:
    return Cand(slot=n, link=f"awg-gw{n}", preferred=preferred, replacing=replacing, name=f"gw{n}", born="")


def test_a_slot_in_replacement_is_last_in_the_order():
    got = act_mod.ranked([_c(1, preferred=True, replacing=True), _c(3), _c(2)])
    assert [g.slot for g in got] == [2, 3, 1]
    got = act_mod.ranked([_c(1), _c(2, preferred=True)], keep=_c(1))
    assert [g.slot for g in got] == [2, 1], "без замен порядок сдвинулся"
    got = act_mod.ranked([_c(2, replacing=True), _c(1, preferred=True, replacing=True)])
    assert [g.slot for g in got] == [1, 2]


def test_the_cold_start_neither_probes_nor_falls_back_to_a_slot_in_replacement(make):
    r = Run(make, slots=[slot(1, preferred=True, replacing=True), slot(2)], alive=())
    assert r.probes(1) == 0
    assert r.c.store.get(ACTIVE) == "2"


def test_the_tick_choice_with_nobody_answering_skips_a_slot_in_replacement(make):
    r = Run(make, slots=[slot(1, preferred=True, replacing=True), slot(2)], alive=())
    r.c.store.put(ACTIVE, "")
    r.tick()
    assert r.c.store.get(ACTIVE) == "2"


def test_the_tick_choice_when_all_are_in_replacement_is_the_first(make):
    r = Run(make, slots=[slot(1, preferred=True, replacing=True), slot(2, replacing=True)], alive=())
    r.c.store.put(ACTIVE, "")
    r.tick()
    assert r.c.store.get(ACTIVE) == "1"


def test_release_with_the_rest_unavailable_goes_to_a_slot_not_in_replacement(make):
    r = Run(make, slots=[slot(1), slot(2, preferred=True), slot(3)], alive=(1,))
    r.tick(8)
    assert r.c.store.get(ACTIVE) == "1"
    r.put(2, replacing=True)
    r.tick()
    r.w.rt.release(1)
    assert r.c.store.get(ACTIVE) == "3"


# ── прочие слоты ─────────────────────────────────────────────────────────────

def test_slots_not_in_replacement_are_probed_and_judged_as_before(make):
    r = Run(make)
    r.w.route.journal.clear()
    verdicts: list[tuple[str | None, str | None]] = []
    for _ in range(20):
        r.tick()
        verdicts.append((r.c.mem.verdicts.get(1), r.c.mem.verdicts.get(2)))
    assert (r.probes(0), r.probes(2)) == (BEFORE_PROBES_ACCESS, BEFORE_PROBES_STANDBY)
    assert verdicts == [("ok", "ok")] * 20
    assert (r.up(1), r.up(2)) == (3, 3)


BEFORE_PROBES_ACCESS = 2
BEFORE_PROBES_STANDBY = 2


# ── зонд резервного — при живой связи ────────────────────────────────────────

def test_a_standby_with_a_stale_handshake_is_not_probed_even_when_its_probe_is_due(make):
    r = Run(make)
    r.tick(3)
    r.fresh_ok(2)
    r.w.route.alive.discard(2)
    r.c.mem.slots[2].standby_next = 0.0
    r.w.route.journal.clear()
    r.tick(2)
    assert r.probes(2) == 0, "резервный без связи зондируется"


def test_a_standby_back_from_a_stale_handshake_loses_its_cache_before_it_expires(make):
    """Шлюз резервного перезагрузился за минуту-другую: срок кэша зонда до обрыва ещё не вышел."""
    r = Run(make)
    r.tick(3)
    r.fresh_ok(2)
    assert r.c.mem.slots[2].standby_next > r.mono[0] + 3 * 31, "стенд не тот: срок кэша выйдет раньше"
    r.w.route.alive.discard(2)
    r.tick(2)
    r.w.route.journal.clear()
    r.w.route.shaking.add(2)
    r.tick()
    assert r.probes(2) >= 1, "связь вернулась — судится кэшем до обрыва"
    got = r.w.rt.slot(2)
    assert (got.verdict, got.up_streak) == ("path", 0)


def test_an_unread_handshake_is_down_and_keeps_the_cache(make):
    r = Run(make)
    r.tick(3)
    r.fresh_ok(2)

    def state(slot: Any) -> Any:
        if int(slot) == 2:
            raise ApiError("failed", {"why": "no_slot"})
        return r.w._link_state(slot)
    r.w.slots._script.reset("link_state")
    r.w.slots.answer_with("link_state", state)
    r.tick()
    assert r.c.mem.verdicts.get(2) == "down" and r.c.mem.slots[2].standby_last == "ok"
    r.w.slots._script.reset("link_state")
    r.w.slots.answer_with("link_state", r.w._link_state)
    r.w.route.journal.clear()
    r.tick()
    assert r.probes(2) == 0 and r.c.mem.verdicts.get(2) == "ok"
