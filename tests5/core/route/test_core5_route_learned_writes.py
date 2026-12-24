"""Снимок наученных адресов транзита пишется на диск только при смене состава; живой процесс продлевает момент `at`
не реже раза в `LEARNED_REFRESH_S`, остановка пишет снимок всегда — с отметкой `stop`. Срок годности снимка живого
процесса считается от `at` с запасом на это продление: после обрыва питания снимок не истекает раньше, чем истёк бы
снимок, переписываемый каждым тактом.

Цена ошибки: снимок в мегабайты целиком на диск каждые пять минут при неизменном составе — сотни записей и fsync
в сутки; продление, которого нет, — снимок долгой жизни без смен истекает, и после перезагрузки транзит «холодный»;
срок без запаса — после обрыва питания снимок истекает на сутки раньше; состав, сменившийся без записи, — после
перезагрузки возвращается прежний.
"""
from __future__ import annotations

import json

import pytest

from awgbot.core.route import ops
from awgbot.core.route.table import Image, View

from tests5.core.route import _make
from tests5.kit.core.system import CORE_STATE

LEARNED = ("203.0.113.5", "203.0.113.6")
IMAGE = Image(dst=("vpn_base",))
T0 = 1_000_000.0


class _Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


def _route(clock: _Clock) -> ops.Route:
    """Маршрут без хоста: снимок — в памяти процесса, снимок уже вернулся в наборы."""
    route = ops.Route.__new__(ops.Route)
    route._returned, route._learned, route._kept, route._saved_at, route._written = True, None, None, 0.0, None
    route._clock = clock
    return route


def _view(*addrs: str) -> View:
    return View({"vpn_base": tuple(addrs)}, 0, (), (), bare=False)


def test_the_same_composition_is_not_written_again_and_the_next_snapshot_tick_is_due_later():
    clock = _Clock()
    route = _route(clock)
    route._save(IMAGE, _view(*LEARNED))
    first = route._kept
    assert first is not None and first["at"] == T0 and "stop" not in first
    clock.now += ops.LEARNED_EVERY_S
    route._save(IMAGE, _view(*reversed(LEARNED)))       # порядок вывода nft — не состав
    assert route._kept is first, "тот же состав переписан"
    assert route._saved_at == clock.now


def test_a_changed_composition_is_written_at_once():
    clock = _Clock()
    route = _route(clock)
    route._save(IMAGE, _view(*LEARNED))
    clock.now += ops.LEARNED_EVERY_S
    route._save(IMAGE, _view(*LEARNED, "203.0.113.7"))
    assert route._kept is not None and route._kept["at"] == clock.now
    assert sorted(route._kept["sets"]["vpn_base"]) == sorted((*LEARNED, "203.0.113.7"))


def test_the_moment_is_refreshed_once_the_refresh_period_passes():
    clock = _Clock()
    route = _route(clock)
    route._save(IMAGE, _view(*LEARNED))
    clock.now = T0 + ops.LEARNED_REFRESH_S - 1
    route._save(IMAGE, _view(*LEARNED))
    assert route._kept is not None and route._kept["at"] == T0
    clock.now = T0 + ops.LEARNED_REFRESH_S
    route._save(IMAGE, _view(*LEARNED))
    assert route._kept["at"] == clock.now, "момент снимка не продлён"


def test_the_stop_writes_the_snapshot_always_and_marks_it():
    clock = _Clock()
    route = _route(clock)
    route._save(IMAGE, _view(*LEARNED))
    clock.now += 1
    route._save(IMAGE, _view(*LEARNED), stop=True)
    assert route._kept is not None and (route._kept["at"], route._kept.get("stop")) == (clock.now, True)


@pytest.mark.parametrize("stop, age, kept", [
    (False, ops.LEARNED_MAX_AGE_S + ops.LEARNED_REFRESH_S - 1, True),
    (False, ops.LEARNED_MAX_AGE_S + ops.LEARNED_REFRESH_S + 1, False),
    (True, ops.LEARNED_MAX_AGE_S - 1, True),
    (True, ops.LEARNED_MAX_AGE_S + 1, False),
], ids=["live-in-term", "live-expired", "stop-in-term", "stop-expired"])
def test_the_term_of_a_live_snapshot_allows_for_the_refresh_and_of_a_stop_one_does_not(stop, age, kept):
    """Живой процесс подтверждал тот же состав и после `at` — до `LEARNED_REFRESH_S`: обрыв питания застаёт момент
    отставшим не больше чем на столько. Снимок остановки подтверждён ровно в `at`."""
    clock = _Clock()
    route = _route(clock)
    body: dict[str, object] = {"at": T0, "sets": {"vpn_base": list(LEARNED)}}
    if stop:
        body["stop"] = True
    route._kept = body
    clock.now = T0 + age
    assert route._load() == ({"vpn_base": list(LEARNED)} if kept else {})


# ── на диске: такты снимка подряд ────────────────────────────────────────────
@pytest.fixture()
def k(core_system):
    nft, _ip = _make.host(core_system)
    return nft


def _snapshot(system) -> bytes:
    [data] = [d for p, d in system.tree(CORE_STATE).items() if p.endswith("route-learned.json")]
    return data


def test_snapshot_ticks_write_the_file_only_when_the_composition_changes(core_system, core_as, core_tick, k,
                                                                         monkeypatch):
    core_as("agent").call("route.dst_ensure", name="vpn_base")
    key = _make.transit(k, "vpn_base")
    k.edit_set(key, "vpn_base", LEARNED)
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", 0.0)
    core_tick()
    saved = _snapshot(core_system)
    for _ in range(3):
        core_tick()
    assert _snapshot(core_system) == saved, "тот же состав переписан тактом снимка"
    k.edit_set(key, "vpn_base", (*LEARNED, "203.0.113.7"))
    core_tick()
    now = json.loads(_snapshot(core_system))
    assert "203.0.113.7" in now["sets"]["vpn_base"] and "stop" not in now
