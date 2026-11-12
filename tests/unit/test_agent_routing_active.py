"""Активный слот у модуля маршрутизации агента (`agent/routing/_active.py`): состав слотов
для автомата, слот, который несёт трафик, переключение под замком и сводка шапки
администратора; у прежнего слоя — те же имена, ключи — те же объекты; слоты спрашивают
маршрутизацию портом в прежней форме вызова; шаги, которые прежний слой подменяет
(состав слотов, ожидание замка, «линк в порядке»), — портом `ActiveHooks`.

Цена ошибки: ключ активного слота, определённый дважды, расходится при первой правке —
сервер после обновления «забывает» активный слот; переключение мимо замка — маршрут и
запись активного двух переключений ложатся вразнобой; «лежащий» посчитан после сброса
окна — ручное удержание на мёртвом слоте не ставится, и автомат тут же уводит трафик
обратно; запись активного и удержания двумя транзакциями — гость на резерве видит
активный без удержания; подмена прежнего слоя не доходит до тела — сборки и экраны,
которые ею управляют, проверяют настоящий замер.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from awgbot.agent.kernel import state
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.routing import _active, _ports
from awgbot.agent.routing import model as m
from awgbot.agent.routing.ops import Routing
from awgbot.agent.slots.link.ops import Link
from awgbot.common import config
from awgbot.proto.errors import ApiError
from tests.routingstand import Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _raw(st, key):
    return state.get(st.kernel.conn(), key)


# ── одно определение ключей ──────────────────────────────────────────────────

def test_the_keys_have_one_definition_and_the_previous_places_hold_the_same_objects():
    from awgbot.domain.services import Services
    pairs = {"_RT_ACTIVE_KEY": _active.RT_ACTIVE_KEY, "_RT_SWITCHED_KEY": _active.RT_SWITCHED_KEY,
             "_RT_HOLD_KEY": _active.RT_HOLD_KEY}
    for name, obj in pairs.items():
        assert getattr(Routing, name) is obj, f"{name}: у модуля — своё определение"
        assert getattr(Services, name) is obj, f"{name}: у прежнего слоя — своё определение"
    assert Services.SWITCH_WAIT_S is _active.SWITCH_WAIT_S


def test_the_bodies_left_the_slots_module():
    """Слоты больше не держат тел: состав для автомата и сводка — у маршрутизации, сам
    модуль слотов спрашивает активный и переключение портом."""
    for name in ("rt_slots", "routing_admin_status", "switch_now"):
        assert not hasattr(Link, name), f"у модуля слотов осталось {name}"
    with pytest.raises(ImportError):
        __import__("awgbot.agent.slots.link._switch")
    for name in ("active", "switch", "rt_slots"):
        assert name not in vars(_ports.Slots), f"маршрутизация всё ещё ходит за {name} портом слотов"


# ── состав и активный ────────────────────────────────────────────────────────

def test_the_active_is_the_recorded_slot_or_the_first_one(st):
    assert st.r.active_gateway() is None, "слотов нет — активного нет"
    st.slot(1, preferred=1)
    st.slot(2)
    assert st.r.active_gateway().id == 1
    st.r.store.set_state(_active.RT_ACTIVE_KEY, "2")
    assert st.r.active_gateway().id == 2
    st.r.store.set_state(_active.RT_ACTIVE_KEY, "7")
    assert st.r.active_gateway().id == 1, "записан убранный слот — первый по порядку"
    only = [st.w.slots[2]]
    assert st.r.active_gateway(only).id == 2, "состав назван — активный из него"


def test_a_spare_goes_last_and_only_beside_real_slots(st):
    spare, peer = SimpleNamespace(id=30, label="spare"), SimpleNamespace(id=29, label="peer")
    asked = []
    st.ports.reserve.guest_spare = lambda: asked.append("guest") or spare
    st.ports.reserve.peer_slot = lambda: asked.append("peer") or peer
    assert st.r.rt_slots() == [], "без своих слотов запасной не встаёт"
    st.slot(1)
    assert [g.id for g in st.r.rt_slots()][-1] == 30
    assert "peer" not in asked, "запасной гостя есть — второй сервер не спрашивают"
    st.ports.reserve.guest_spare = lambda: None
    assert [g.id for g in st.r.rt_slots()] == [1, 29]


# ── переключение ─────────────────────────────────────────────────────────────

class _Lock:
    def __init__(self, free=True):
        self.free, self.seen, self.held = free, [], 0

    def acquire(self, blocking=True, timeout=-1):
        self.seen.append(timeout)
        if self.free:
            self.held += 1
        return self.free

    def release(self):
        self.held -= 1

    def __enter__(self):
        self.acquire()

    def __exit__(self, *exc):
        self.release()


def test_the_button_waits_its_time_and_the_removal_waits_as_long_as_needed(st):
    st.slot(1)
    st.slot(2)
    lock = st.ports.routing.switch_lock = _Lock()
    st.r.gateway_switch(2, manual=True)
    st.r.gateway_switch(1, manual=True, wait=True)
    assert lock.seen == [_active.SWITCH_WAIT_S, -1] and lock.held == 0


def test_a_busy_lock_refuses_and_writes_nothing(st):
    st.slot(1)
    st.slot(2)
    st.ports.routing.switch_lock = _Lock(free=False)
    with pytest.raises(ServiceError):
        st.r.gateway_switch(2, manual=True)
    assert _raw(st, _active.RT_ACTIVE_KEY) is None and st.w.calls_of("switch_active") == []


def test_a_refusal_inside_the_lock_releases_it(st):
    st.slot(1)
    lock = st.ports.routing.switch_lock = _Lock()
    with pytest.raises(ServiceError):
        st.r.gateway_switch(9, manual=True)
    assert lock.held == 0


def test_the_slot_already_active_changes_nothing(st):
    st.slot(1)
    st.slot(2)
    commits = st.kernel.commits
    assert st.r.gateway_switch(1, manual=True).id == 1
    assert st.w.calls_of("switch_active") == [] and st.kernel.commits == commits


def test_a_hand_on_a_dead_slot_holds_it_counted_before_the_window_is_reset(st):
    """«Лежащий» — по окну до сброса; окно нового и память зондов обоих — с чистого листа;
    активный и удержание — одной транзакцией."""
    st.slot(1)
    st.slot(2)
    for _ in range(st.r._rt_fail_need()):
        st.r._rt_window_push(2, False)
    st.r.live.standby_last.update({1: "ok", 2: "down"})
    st.r.live.active_probe[1] = object()
    commits = st.kernel.commits
    st.r.gateway_switch(2, manual=True)
    assert st.kernel.commits == commits + 1, "активный и удержание — одной транзакцией"
    assert (_raw(st, _active.RT_ACTIVE_KEY), _raw(st, _active.RT_HOLD_KEY)) == ("2", "2")
    assert _raw(st, _active.RT_SWITCHED_KEY) is None, "рука не трогает интервал автомата"
    assert st.r._rt_window(2) == [] and st.r.live.standby_last == {} and st.r.live.active_probe == {}
    assert st.w.calls_of("switch_active") == [("switch_active", "awglink2")]


def test_a_hand_on_a_live_slot_clears_the_hold_and_the_automaton_stamps_the_time(st):
    st.slot(1)
    st.slot(2)
    st.r.store.set_state(_active.RT_HOLD_KEY, "1")
    st.r.store.set_state("routing_gw_2_up_streak", "3")
    for _ in range(st.r._rt_fail_need()):
        st.r._rt_window_push(2, False)                   # окно помнит провал, но три хороших подряд — ожил
    st.r.gateway_switch(2, manual=True)
    assert _raw(st, _active.RT_HOLD_KEY) == ""
    st.r.gateway_switch(1, manual=False)
    assert _raw(st, _active.RT_SWITCHED_KEY) == st.clock.moment() and _raw(st, _active.RT_HOLD_KEY) == ""


def test_the_contract_switch_goes_to_its_own_body(st):
    st.slot(1)
    st.slot(2)
    st.r.switch(2)
    assert _raw(st, _active.RT_ACTIVE_KEY) == "2" and _raw(st, _active.RT_HOLD_KEY) == ""


# ── сводка шапки ─────────────────────────────────────────────────────────────

def test_the_admin_summary_names_the_carrier_and_the_standby_states(st):
    assert st.r.routing_admin_status() is None
    st.slot(1, preferred=1)
    for n in (2, 3, 4):
        st.slot(n)
    st.w.slots[1].label = "lab"
    st.w.devs[1] = SimpleNamespace(name="NASPi")
    st.r.store.set_state("routing_gw_2_up_streak", "3")
    for _ in range(st.r._rt_fail_need()):
        st.r._rt_window_push(3, False)
    got = st.r.routing_admin_status()
    assert (got["ok"], got["active"], got["active_slot"], got["active_virtual"]) == (True, "NASPi (lab)", 1, False)
    assert [(s["slot"], s["state"]) for s in got["standby"]] == [(2, "alive"), (3, "dead"), (4, "unknown")]


def test_a_virtual_carrier_is_named_by_its_label(st):
    st.slot(1)
    st.ports.slots.virtual = lambda gw: True
    st.w.slots[1].label = "peer"
    got = st.r.routing_admin_status()
    assert got["active"] == "peer" and got["active_virtual"] is True


# ── прежний слой: имена, порты, подмены ──────────────────────────────────────

@pytest.fixture()
def slot(services, make_active_client):
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    return services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)


@pytest.mark.parametrize("name,call,body", [
    ("rt_slots", lambda s: s.rt_slots(), "own_rt_slots"),
    ("active_gateway", lambda s: s.active_gateway([]), "active_gateway"),
    ("gateway_switch", lambda s: s.gateway_switch(1, manual=True, wait=True), "gateway_switch"),
    ("routing_admin_status", lambda s: s.routing_admin_status(), "routing_admin_status"),
])
def test_the_previous_names_go_to_the_routing_body(services, monkeypatch, name, call, body):
    seen = []
    sentinel = object()

    def patched(*a, **kw):
        seen.append((a, kw))
        return sentinel
    monkeypatch.setattr(services.agent.routing, body, patched)
    assert call(services) is sentinel, f"{name}: ответ не тела маршрутизации"
    expected = {"active_gateway": (([],), {}), "gateway_switch": ((1,), {"manual": True, "wait": True})}
    assert seen == [expected.get(name, ((), {}))], f"{name}: форма вызова тела — не прежняя"


def test_the_slots_ask_routing_through_their_port(services, monkeypatch):
    """Модуль слотов зовёт прежний метод — подмена на экземпляре доходит; без подмены —
    тело маршрутизации."""
    seen = []
    monkeypatch.setattr(services.agent.routing, "gateway_switch",
                        lambda slot_id, *, manual, wait=False: seen.append((slot_id, manual, wait)))
    services.agent.link.switch(2, manual=True, wait=True)
    assert seen == [(2, True, True)]
    marker = object()
    monkeypatch.setattr(services, "active_gateway", lambda: marker)
    assert services.agent.link.active_gateway() is marker


def test_patches_of_the_previous_layer_reach_the_active_steps(services, slot, monkeypatch):
    spare = SimpleNamespace(id=30, device_id=0, label="spare")
    monkeypatch.setattr(services, "guest_rf_spare", lambda: spare)
    assert services.rt_slots()[-1] is spare
    monkeypatch.setattr(services, "rt_slots", lambda: [spare])
    assert services.agent.routing.active_gateway() is spare, "состав — подменой прежнего слоя"
    monkeypatch.setattr(services, "SWITCH_WAIT_S", 0.125)
    assert services.agent.routing.switch_wait() == 0.125
    monkeypatch.setattr(services, "routing_link_ok", lambda: "ok-sentinel")
    assert services.routing_admin_status()["ok"] == "ok-sentinel"


def test_the_previous_composition_runs_its_body_once(services, slot, monkeypatch):
    original = services.rt_slots
    entered = []

    def counted():
        entered.append(1)
        return original()
    monkeypatch.setattr(services, "rt_slots", counted)
    services.active_gateway()
    assert entered == [1], "состав слотов — один вход в прежний метод, без рекурсии"


def test_the_contract_switch_does_not_go_through_the_previous_method(services, slot, monkeypatch):
    """Операция договора зовёт своё тело: прежний метод не трогается, а ожидание замка
    читается у экземпляра прежнего слоя."""
    from awgbot.infra import routing as infra_routing
    pi2 = services.add_device(services.admin_client().id, "Pi2")
    services.db.gateway_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)

    def refuse(*a, **kw):
        raise AssertionError("операция договора ушла в прежний метод")
    monkeypatch.setattr(services, "gateway_switch", refuse)
    monkeypatch.setattr(services, "SWITCH_WAIT_S", 0.05)
    held, release = threading.Event(), threading.Event()

    def automaton():
        with infra_routing.switch_lock:
            held.set()
            release.wait(10)
    t = threading.Thread(target=automaton)
    t.start()
    try:
        assert held.wait(10)
        with pytest.raises(ApiError) as e:
            services.agent.routing.switch(2)
        assert (e.value.data or {})["why"] == m.BUSY
    finally:
        release.set()
        t.join(10)
