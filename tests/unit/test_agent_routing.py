"""Модуль маршрутизации агента (`agent/routing`) с подставными соседями: личный
список и причины отказов, разрешение профилям и кому сказать, переключатели
устройств и их отказы, переключение слота рукой, удержание и автомат такта,
запись ключей состояния и строк списка, шаги через порт прежнего слоя,
операции договора по проводу; у прежнего слоя — те же объекты и память.

Цена ошибки: домен без причины отказа — человек не узнает, почему список не
принял строку; разрешение без сверки наборов — режим «включён», а трафик идёт
мимо; переключатель шлюзу — его российский трафик вернулся бы по линку на тот
же шлюз; удержание, которое автомат не снимает, — трафик навсегда на ожившем
резерве; ключ, записанный не тем видом транзакции, — лишний пакет резерва на
каждый такт; шаг мимо порта прежнего слоя — подмена в тестах и сборках
перестаёт доходить до модуля.
"""
from __future__ import annotations

from typing import Protocol

import pytest

from awgbot.agent.kernel import state
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS, DATA
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.routing import api as routing_api, domains
from awgbot.agent.routing import model as m
from awgbot.agent.routing.store import Store
from awgbot.proto import events as ev
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from tests import eventkit
from tests.routingstand import ADMIN, PARTICIPANT, T0, Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> str:
    return str((e.value.data or {})["why"])


# ── личный список ────────────────────────────────────────────────────────────

def test_domains_are_added_with_reasons_for_the_rest_and_reconciled_once(st):
    st.profile(7, allowed=1)
    got = st.r.domains_add(7, ["https://www.Ozon.ru/x", "1.2.3.4", "mail.example.org", "bad_name", "ozon.ru"])
    assert got.added == ["ozon.ru"]
    assert sorted((r.entry, r.why) for r in got.refused) == [
        ("1.2.3.4", "ip"), ("bad_name", "format"), ("mail.example.org", "reserved")]
    assert (got.over_limit, got.limit, got.routed_now, got.routed_later) == (0, 100, 0, 1)
    assert st.r.domains(7) == ["ozon.ru"]
    assert len(st.w.calls_of("chain")) == 1, "одна сверка наборов на пачку"
    again = st.r.domains_add(7, ["ozon.ru"])
    assert again.added == [] and [(r.entry, r.why) for r in again.refused] == [("ozon.ru", "duplicate")]


def test_the_list_has_a_ceiling(st):
    st.w.settings["app.routing.user_domains_max"] = 2
    got = st.r.domains_add(7, ["a.ru", "b.ru", "c.ru"])
    assert (got.added, got.over_limit, got.limit) == (["a.ru", "b.ru"], 1, 2)


def test_remove_and_clear_answer_what_changed_and_reconcile_only_then(st):
    st.r.domains_add(7, ["a.ru", "b.ru"])
    n = len(st.w.calls_of("chain"))
    assert st.r.domain_remove(7, "zz.ru") is False and len(st.w.calls_of("chain")) == n
    assert st.r.domain_remove(7, "a.ru") is True and len(st.w.calls_of("chain")) == n + 1
    assert st.r.domains_clear(7) == 1 and st.r.domains(7) == []
    assert st.r.domains_clear(7) == 0


def test_the_human_reason_and_the_contract_reason_come_from_one_parse():
    accepted, rejected = domains.parse_entries("ozon.ru 10.0.0.1 x", denylist=())
    assert accepted == ["ozon.ru"]
    assert [(c, why) for c, _t, why in rejected] == [("10.0.0.1", "ip"), ("x", "format")]
    assert domains.parse_batch("ozon.ru 10.0.0.1 x")[1] == [(c, t) for c, t, _w in rejected]


def test_a_list_row_keeps_the_moment_of_the_module_clock(st):
    st.r.domains_add(7, ["a.ru"])
    row = st.kernel.conn().execute("SELECT added_at FROM client_routing_domains").fetchone()
    assert row["added_at"] == st.clock.moment() == T0.isoformat(timespec="seconds")


# ── ключи состояния ──────────────────────────────────────────────────────────

def test_state_keys_are_written_once_and_marked_by_their_replica_rule(st):
    kinds: list[str] = []
    st.kernel.on_commit(kinds.append)
    store = Store(st.kernel)
    assert store.set_state("routing_link_ok", "1") is True
    assert store.set_state("routing_link_ok", "1") is False, "то же значение второй раз не пишется"
    assert store.set_state("routing_manual_hold", "2") is True
    assert kinds == [COUNTERS, DATA], "удержание едет гостю — данные; рубильник — счётчик"
    assert state.get(st.kernel.conn(), "routing_link_ok") == "1"


# ── разрешение профилям ──────────────────────────────────────────────────────

def test_granting_turns_on_every_device_and_tells_the_owner_and_each_holder(st):
    st.profile(7, tg=70)
    st.profile(8, tg=80)
    st.device(1, 7)
    st.device(2, 7, holder_client_id=8, holder_tg_id=80)
    st.device(3, 7, holder_client_id=8, holder_tg_id=80)
    tells = st.r.profiles_put([7], True)
    assert sorted((t.to, t.what, t.profile, t.devices) for t in tells) == [
        (7, "granted", 7, 1), (8, "granted", 7, 2)]
    assert all(d.routing_on for d in st.w.devs.values())
    assert st.r.counts(7) == m.Counts(on=1, total=1)
    assert st.r.profiles_put([7], True) == [], "флаг уже такой — ни устройств, ни уведомлений"


def test_the_previous_layer_path_tells_the_owner_and_the_holder_by_event(st):
    """Выдача прежним путём — событием владельцу (`user`) и держателю (`holder`) участниками их
    профилей, поля — профиль владельца; ответ — пустой перечень."""
    st.profile(7, tg=70)
    st.device(2, 7, holder_client_id=8, holder_tg_id=80)
    st.profile(8, tg=80)
    for allowed, kind in ((True, ev.evt_regionalRouting_access_granted), (False, ev.evt_regionalRouting_access_revoked)):
        assert st.r.set_routing_allowed_many([7], allowed) == []
        said = eventkit.take(st)
        assert [(e.kind, e.role, e.pid) for e in said] == [(kind, "user", PARTICIPANT + 7),
                                                           (kind, "holder", PARTICIPANT + 8)]
        assert all(e.fields == {"profile": {"id": 7, "name": "P7"}} for e in said), said


def test_nobody_without_an_account_hears_of_the_grant_and_a_holder_of_two_devices_hears_once(st):
    st.profile(7)
    st.profile(8, tg=80)
    st.profile(9, tg=90)
    st.device(2, 7, holder_client_id=8, holder_tg_id=80)
    st.device(3, 7, holder_client_id=8, holder_tg_id=80)
    st.device(4, 7, holder_client_id=9)                  # у держателя нет аккаунта — и прежде не писали
    assert st.r.set_routing_allowed_many([7], True) == []
    assert eventkit.said(st) == [(ev.evt_regionalRouting_access_granted, "", "holder", PARTICIPANT + 8)]


def test_the_contract_grant_answers_whom_to_tell_and_issues_no_event(st):
    """Операция договора отвечает вызывающему, кому сказать, — событий сама не выпускает (иначе
    сказано было бы дважды)."""
    st.profile(7, tg=70)
    assert [t.to for t in st.r.profiles_put([7], True)] == [7]
    assert eventkit.queued(st) == []


def test_the_administrator_is_who_identity_names(st):
    """Разрешение у администратора по умолчанию — по ответу идентичности, а не по номеру аккаунта."""
    admin = st.w.clients[ADMIN]
    assert st.r.routing_allowed_for(admin) is True
    assert ADMIN not in [c.id for c in st.r.routing_grantable_clients()]
    st.r.routing_device_counts(ADMIN)
    assert st.w.calls_of("subject_admin")[-1] == ("subject_admin", ADMIN)
    st.w.admin = None
    assert st.r.routing_allowed_for(admin) is False
    assert ADMIN in [c.id for c in st.r.routing_grantable_clients()]


def test_health_is_nothing_for_a_profile_without_access_and_the_cached_verdict_otherwise(st):
    st.profile(7)
    assert st.r.health(7) is None
    st.profile(7, allowed=1)
    assert st.r.health(7) is True
    st.r.store.set_state(st.r._RT_LINK_KEY, "0")
    assert st.r.health(7) is False
    st.w.settings["app.routing.enabled"] = False
    assert st.r.health(7) is None


# ── переключатели устройств ──────────────────────────────────────────────────

def test_a_device_switch_goes_with_its_twin(st):
    st.profile(7, allowed=1)
    st.device(1, 7)
    st.device(2, 7, twin=1)
    st.r.device_put(1, True)
    assert st.w.devs[1].routing_on == 1 and st.w.devs[2].routing_on == 1


def test_device_switches_refuse_a_gateway_and_an_owner_without_access(st):
    st.profile(7)
    st.device(1, 7)
    st.device(2, ADMIN, is_gateway=True)
    with pytest.raises(ApiError) as e:
        st.r.device_put(1, True)
    assert _why(e) == m.NOT_ALLOWED
    with pytest.raises(ApiError) as e:
        st.r.devices_put([m.DeviceSwitch(device=2, on=True)])
    assert _why(e) == m.GATEWAY
    st.r.device_put(1, False)                            # выключить можно всегда
    st.profile(7, allowed=1)
    assert st.r.devices_put([m.DeviceSwitch(device=1, on=True)]) == 1
    assert st.r.devices_put([m.DeviceSwitch(device=1, on=True)]) == 0, "без изменения — ноль и без сверки"


# ── переключение и удержание ─────────────────────────────────────────────────

def test_switch_by_hand_goes_to_its_own_body_and_refuses_by_reason(st):
    st.slot(1, preferred=1)
    st.slot(2)
    with pytest.raises(ApiError) as e:
        st.r.switch(5)
    assert _why(e) == m.NO_SLOT
    st.w.busy = True
    with pytest.raises(ApiError) as e:
        st.r.switch(2)
    assert _why(e) == m.BUSY
    st.w.busy = False
    st.r.switch(2)
    assert st.w.calls_of("switch_active") == [("switch_active", "awglink2")]
    assert st.r.state().active == 2


def _tick_until(st, n):
    notes = []
    for _ in range(n):
        notes += st.r.routing_liveness_tick()
    return notes


def test_the_tick_switches_to_a_live_standby_and_says_so_without_sound(st):
    st.slot(1, preferred=1)
    st.slot(2)
    _tick_until(st, 3)
    st.w.probe[1] = "down"
    notes = _tick_until(st, 5)
    assert st.r.store.get_state(st.r._RT_ACTIVE_KEY) == "2"
    assert notes == [], "переключение — событием очереди, не уведомлением"
    assert eventkit.said(st) == [(ev.evt_regionalRouting_gateway_switched, "", "admin", 0)]
    [moved] = eventkit.queued(st, ev.evt_regionalRouting_gateway_switched)
    assert (moved.fields["from"]["id"], moved.fields["to"]["id"], moved.fields["reason"]) == (1, 2, "down")
    assert ("switch_active", "awglink2") in st.w.calls
    assert st.r.state().standby == [m.Standby(slot=1, standing="unknown")], "окна обоих — с чистого листа"


def test_a_hand_hold_keeps_the_dead_slot_until_it_comes_back(st):
    st.slot(1, preferred=1)
    st.slot(2)
    st.w.probe[1] = "down"
    st.r.store.set_state(st.r._RT_HOLD_KEY, "1")
    notes = _tick_until(st, 6)
    assert st.r.store.get_state(st.r._RT_ACTIVE_KEY) is None, "удержание — автомат не переключает"
    assert notes == [], "недоступность — событием очереди, не уведомлением"
    [down] = eventkit.take(st)
    assert (down.name, down.role, down.urgency, down.fields["slot"]["id"]) == (
        f"{ev.evt_regionalRouting_unavailable}.gateway_down", "admin", "normal", 1)
    st.w.probe[1] = "ok"
    assert _tick_until(st, 3) == []
    assert st.r.store.get_state(st.r._RT_HOLD_KEY) == "", "ожил — удержание снято"


def test_a_slot_in_replacement_is_unavailable(st):
    st.slot(1)
    st.w.replacing.add(1)
    assert st.r._rt_unavailable(1) is True


# ── шаги через порт прежнего слоя ────────────────────────────────────────────

def test_hooked_steps_go_through_the_previous_layer_when_it_is_named(st):
    seen = []

    class Hooks:
        def probe_slot(self, gw, active):
            seen.append(("probe", gw.id, active))
            return "ok"

        def read_cache(self, kind):
            return ["a.ru"]

        def idle_probe_interval(self):
            return 0.0

        def standby_interval(self):
            return 0

        def window_size(self):
            return 4

        def reconcile(self):
            seen.append(("reconcile",))

        def available(self):
            return True

        def engaged(self):
            return True

        def probe(self):
            return "ok"

    from dataclasses import replace
    from awgbot.agent.routing.ops import Routing
    r = Routing(st.kernel, clock=st.clock, ports=replace(st.ports, hooks=Hooks()), events=st.events)
    st.slot(1)
    st.slot(2)
    r.routing_liveness_tick()
    assert ("probe", 2, False) in seen
    r.set_routing_device(999, True)
    r.domains_add(7, ["b.ru"])
    assert seen.count(("reconcile",)) == 1, "сверка — тем шагом, который назвал прежний слой"
    assert r._rt_fail_need() == 2 and r.routing_lists_info()["count"] == 1


# ── прежний слой ─────────────────────────────────────────────────────────────

def test_the_previous_layer_keeps_the_same_memory(services):
    services._rt_window_push(1, False)
    assert services.__dict__["_rt_windows"] == {1: [False]}, "окно лежит там же, где его читает съёмка стенда"
    assert services.agent.routing.live is services.__dict__["_rt_live"]


def test_the_previous_layer_answers_the_add_with_its_type(services, make_active_client):
    c = make_active_client()
    got = services.routing_add_domains(c.id, "a.ru 1.2.3.4")
    assert type(got).__name__ == "RoutingAddResult"
    assert got.added == ["a.ru"] and [entry for entry, _ in got.rejected] == ["1.2.3.4"]
    assert got.rejected[0][1], "причина отказа — словами, как прежде"


def test_the_previous_layer_patches_reach_the_module(services, make_active_client, monkeypatch):
    c = make_active_client()
    services.db.add_routing_domain(c.id, "a.ru")
    calls = []
    monkeypatch.setattr(services, "reconcile_routing", lambda: calls.append(1))
    assert services.agent.routing.routing_clear_domains(c.id) == 1
    assert calls == [1], "сверка — подменённым методом прежнего слоя"
    monkeypatch.setattr(services, "routing_available", lambda: False)
    assert services.agent.routing.routing_available() is False


# ── провод ───────────────────────────────────────────────────────────────────

class _RoutingApi(Protocol):
    domains = routing_api.Api.domains
    domains_add = routing_api.Api.domains_add
    switch = routing_api.Api.switch
    counts = routing_api.Api.counts
    state = routing_api.Api.state


def _wire(st: Stand):
    d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}), greeter=None,
                   actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)}, idem=DbIdem(st.kernel),
                   on_act=ActionLog(st.kernel).on_act, read_scope=st.kernel.snapshot)
    d.add("routing", _RoutingApi, st.r)
    seq = iter(range(1, 1000))

    def call(method: str, **params):
        n = next(seq)
        return d.handle(Session("bot"), Request(f"routing.{method}", params, Meta("telegram:1", idem=f"k{n}"), n))[0]
    return call


def test_the_contract_operations_answer_over_the_wire(st):
    call = _wire(st)
    st.slot(1)
    got = call("domains_add", profile=7, entries=["ozon.ru", "1.2.3.4"])
    assert got.error is None and got.result["added"] == ["ozon.ru"]
    assert got.result["refused"] == [{"entry": "1.2.3.4", "why": "ip"}]
    assert call("domains", profile=7).result == ["ozon.ru"]
    assert call("counts", profile=ADMIN).result == {"on": 0, "total": 0}
    refused = call("switch", slot=9)
    assert refused.error is not None and refused.error.data["why"] == m.NO_SLOT
    s = call("state").result
    assert (s["provisioned"], s["enabled"], s["working"], s["active"]) == (True, True, True, 1)
