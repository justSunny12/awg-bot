"""Запасной слот «шлюзы резерва» у гостевого экземпляра (`zone.GuestSpare`, исполнение порта `routing.Spare`).

Цена ошибки: запасной слот без разрешения бота резерва — РФ-трафик пользователей уходит через шлюзы сервера, который
их не даёт; слот, разрешённый, но не названный, — при падении шлюзов основы у пользователей второго сервера пропадает
РФ-доступ, хотя шлюзы резерва живы; липкий запасной — трафик не возвращается на ожившие шлюзы основы; замер на каждом
вызове — лишние зонды наружу по каждому такту; `pair()` у гостя — правило линка пары на хосте, которого у гостя нет.
"""
from __future__ import annotations

import ipaddress

import pytest

from awgbot.agent.reserve.guest.ctl.model import HostedState, PrimaryState
from awgbot.agent.reserve.zone.model import RF_SPARE_ID, RF_SPARE_IF, SPARE_JITTER
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Monitor
from tests5.kit import FakeClock, fake
from tests5.reserve.zone import _make as M

RF_CIDR = "169.254.77.4/30"
IDLE_S = 300                                        # срок замера несущего трафик (`IdleProbe`)
STANDBY_S = 600                                     # срок замера ждущего (`routing.monitor().standby_probe`)
# срок несущего трафик здесь 0: его берут у `IdleProbe`, а не у числа автомата запасного маршрута
MONITOR = Monitor(probe=30, window=10, need=3, auto=True, min_interval=600,       # type: ignore[arg-type]
                  standby_probe=STANDBY_S, idle_probe=0)                         # type: ignore[arg-type]


def _hosted(rf_via: bool) -> HostedState:
    primary = PrimaryState(status="dead", since=None, healthy=False, can_return=False)
    return HostedState(name="Beta", self_host="203.0.113.10", since=None, reason="button", primary=primary,
                       return_immediate=True, own_name="Alpha", rf_via=rf_via, rf_cidr=RF_CIDR, tg_hold="")


def _routing():
    routing = fake(routing_api.Api)
    routing.answer("probe_via", "ok")
    routing.answer("monitor", MONITOR)
    return routing


@pytest.fixture
def spare():
    routing = _routing()
    box: dict[str, object] = {"hosted": _hosted(True)}
    sp = M.guest_spare(lambda: box["hosted"], routing, M.idle_probe(IDLE_S), FakeClock())
    return sp, routing, box


def test_the_spare_exists_while_the_reserve_allows_rf_via(spare):
    sp, _routing, box = spare
    (route,) = sp.slots()
    assert route.slot == RF_SPARE_ID and route.link == RF_SPARE_IF, "запасной слот гостя не тот"
    hosts = {str(a) for a in ipaddress.ip_network(RF_CIDR).hosts()}
    assert route.via in hosts, "шлюз запасного — не адрес в /30 РФ-трафика зоны"
    box["hosted"] = _hosted(False)
    assert sp.slots() == [], "запасной без разрешения бота резерва"
    box["hosted"] = None
    assert sp.slots() == [], "запасной без слов бота резерва"


def test_the_guest_has_no_absent_reason_and_no_pair_hop(spare):
    sp, _routing, _box = spare
    assert sp.absent() is None
    assert sp.pair() is None, "у гостя правило линка пары"


def test_the_spare_yields_to_a_stable_slot_of_the_primary(spare):
    sp, _routing, _box = spare
    assert sp.yields(RF_SPARE_ID, [1]) is True, "запасной липкий — трафик не вернётся на шлюз основы"
    assert sp.yields(RF_SPARE_ID, []) is False, "запасной уступил, когда уступать некому"


def test_a_standby_spare_is_probed_through_its_table_with_its_mark(spare):
    sp, routing, _box = spare
    assert sp.verdict(RF_SPARE_ID, False) == "ok"
    call = routing.calls_of("probe_via")[-1]
    assert call["link"] == RF_SPARE_IF and call["standby"] is True
    assert call["mark"] == 1 << RF_SPARE_ID, "замер запасного не через его таблицу"


def test_between_probes_the_last_verdict_stands(spare):
    sp, routing, _box = spare
    routing.reset("probe_via").answer("probe_via", "down")
    assert sp.verdict(RF_SPARE_ID, False) == "down"
    routing.reset("probe_via").answer("probe_via", "ok")
    assert sp.verdict(RF_SPARE_ID, False) == "down", "между замерами — не последний вердикт"
    assert len(routing.calls_of("probe_via")) == 1, "замер на каждом вызове"


def test_the_spare_carrying_traffic_is_probed_as_active(spare):
    sp, routing, _box = spare
    sp.verdict(RF_SPARE_ID, True)
    assert routing.calls_of("probe_via")[-1]["standby"] is False


# ── сроки замера ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("active, every", [(False, STANDBY_S), (True, IDLE_S)], ids=["standby", "active"])
@pytest.mark.parametrize("rnd", [0.0, 0.999], ids=["shortest", "longest"])
def test_the_next_probe_comes_after_its_term_with_the_shift(active, every, rnd):
    """Ждущий — по редкому сроку автомата, несущий трафик — по сроку зондов активного; оба со сдвигом ± SPARE_JITTER:
    раньше нижней границы сдвига замера нет, после верхней — есть."""
    clock, routing = FakeClock(), _routing()
    sp = M.guest_spare(lambda: _hosted(True), routing, M.idle_probe(IDLE_S), clock, rnd=lambda: rnd)
    sp.verdict(RF_SPARE_ID, active)
    term = every * (1.0 - SPARE_JITTER + 2.0 * SPARE_JITTER * rnd)
    clock.shift(seconds=term - 1)
    sp.verdict(RF_SPARE_ID, active)
    assert len(routing.calls_of("probe_via")) == 1, "замер раньше своего срока — маячок наружу"
    clock.shift(seconds=2)
    sp.verdict(RF_SPARE_ID, active)
    assert len(routing.calls_of("probe_via")) == 2, "срок замера прошёл, а вердикт прежний"


def test_a_zero_term_probes_on_every_call():
    routing = _routing()
    sp = M.guest_spare(lambda: _hosted(True), routing, M.idle_probe(0), FakeClock())
    sp.verdict(RF_SPARE_ID, True)
    sp.verdict(RF_SPARE_ID, True)
    assert len(routing.calls_of("probe_via")) == 2
