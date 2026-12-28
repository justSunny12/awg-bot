"""Живость слотов, активный слот, переключение рукой и автоматом, слот чужой линии, холодный старт, снятие слота,
таблица слота, применение на хост и его отказ, развёртывание, порты для слотов и учёта трафика.

Цена ошибки: шлюз другой линии выпуска («требует обновления») продолжает нести российский трафик и роняет его;
трафик гаснет без слова администратору; после перезагрузки хоста трафик ложится на слот, которого нет или
который чужой линии; снятый слот остаётся активным и трафик уходит в пустой линк; отказ службы хоста при
сверке приходит тревогой каждые пять минут или не приходит вовсе; развёртывание, отказавшее на шаге, отвечает
«готово».
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.sched import Period
from awgbot.agent.routing.model import UP_STREAK
from awgbot.agent.slots.model import SlotRoute
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from awgbot.agent.peers.model import Iface
from tests5.people.devices._make import MAIN

from ._make import ADMIN_ADDR, ON, SUBNET, World, slot, two as _two, seen as _seen

SWITCHED, DOWN = "evt_regionalRouting_gateway_switched", "evt_regionalRouting_unavailable"
APPLY_FAILED, APPLY_BACK = "evt_regionalRouting_apply_failed", "evt_regionalRouting_apply_restored"


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def test_the_ticks_of_the_module(make):
    w = make()
    jobs = {j.name: j for j in w.built.jobs}
    assert set(jobs) == {"routing.liveness", "routing.sync", "routing.lists", "routing.feeds", "routing.host",
                         "routing.provision", "routing.grants_told"}
    assert set(jobs["routing.liveness"].wake) == {"slots"}
    sync = jobs["routing.sync"]
    assert (sync.when() if callable(sync.when) else sync.when) == Period("monitor")
    assert set(sync.wake) == {"users", "devices", "slots"}
    assert set(jobs["routing.host"].wake) == {"peers", "resolver"}
    assert [s.name for s in w.built.starts] == ["routing.host", "routing.cold_start"]


def test_the_liveness_period_follows_its_setting(make):
    w = make(settings={"app.routing.probe_seconds": 45})
    job = w.job("routing.liveness")
    assert job.jitter > 0
    assert any(d.key == "app.routing.probe_seconds" for d in job.rethink), "период замера не пересчитывается"


@pytest.mark.parametrize(("alive", "want"), [({1, 2}, 1), ({2}, 2)], ids=["both", "second"])
def test_the_cold_start_takes_the_first_answering_usable_slot_by_number(make, alive, want):
    w = make(settings=dict(ON), slots=[slot(1), slot(2)])
    w.route.alive = alive
    w.run_start()
    assert w.rt.active().slot == want


def test_the_cold_start_never_takes_a_slot_of_another_line(make):
    w = make(settings=dict(ON), slots=[slot(1, usable=False), slot(2)])
    w.route.alive = {1, 2}
    w.run_start()
    assert w.rt.active().slot == 2, "холодный старт выбрал шлюз чужой линии"


def test_a_slot_of_another_line_is_not_measured_and_not_named(make):
    w = _two(make)
    w.slot_list = [slot(1), slot(2), slot(3, usable=False)]
    w.route.alive.add(3)
    w.tick("routing.liveness")
    assert {h.slot for h in w.rt.slots()} == {1, 2}, "слот чужой линии назван в живости"
    marks = {a["mark"] for op, a in w.route.journal if op == "route.probe"}
    assert 1 << 3 not in marks, "слот чужой линии мерился"
    with pytest.raises(ApiError) as e:
        w.rt.slot(3)
    assert _why(e) == ("failed", "line") and e.value.data.get("slot") == 3


def test_a_missing_slot_is_no_slot(make):
    w = _two(make)
    with pytest.raises(ApiError) as e:
        w.rt.slot(9)
    assert _why(e) == ("failed", "no_slot")


def test_the_active_slot_is_first_among_the_slots(make):
    w = _two(make)
    got = w.rt.slots()
    assert got[0].slot == w.rt.active().slot and got[0].standing == "alive"
    assert all(h.up_streak >= UP_STREAK for h in got), "три хороших замера подряд не сделали слот стабильным"


def test_a_switch_by_hand_moves_the_traffic_and_is_not_said(make):
    """Как в 4.2.0: о своём действии администратору не говорится (события нет)."""
    w = _two(make)
    w.events("routing").clear()
    with w.as_(1):
        w.rt.switch(2)
    assert w.rt.active().slot == 2 and w.route.route == "awg-gw2"
    assert _seen(w, SWITCHED) == [], "о ручном переключении сказано администратору"


def test_a_switch_to_the_carrying_slot_is_nothing(make):
    w = _two(make)
    w.events("routing").clear()
    with w.as_(1):
        w.rt.switch(1)
    assert _seen(w, SWITCHED) == [] and w.rt.active().slot == 1


@pytest.mark.parametrize(("target", "why"), [(9, "no_slot"), (3, "line")])
def test_a_switch_to_a_missing_or_foreign_line_slot_is_refused(make, target, why):
    w = _two(make)
    w.slot_list.append(slot(3, usable=False))
    with w.as_(1), pytest.raises(ApiError) as e:
        w.rt.switch(target)
    assert _why(e) == ("failed", why)
    assert w.rt.active().slot == 1


def test_a_dead_carrying_slot_hands_the_traffic_to_a_live_one(make):
    w = _two(make)
    w.events("routing").clear()
    w.route.alive = {2}
    for _ in range(12):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert w.rt.active().slot == 2, "автомат не переложил трафик с молчащего слота"
    ev = _seen(w, SWITCHED)
    assert [(e.fields["from"]["id"], e.fields["to"]["id"], e.fields["reason"]) for e in ev] == [(1, 2, "down")]


def test_a_carrying_slot_whose_gateway_answers_without_a_way_out_is_path(make):
    """Вердикт прежнего несущего: зонд наружу не прошёл, а рукопожатие линка свежее — `path` (шлюз отвечает,
    за ним нет интернета), молчит и линк — `down`; зонд каждый такт — множитель простоя 0."""
    w = _two(make, settings={**ON, "app.routing.probe_idle_multiplier": 0})
    w.events("routing").clear()
    w.route.alive, w.route.shaking = {2}, {1}
    for _ in range(12):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    ev = _seen(w, SWITCHED)
    assert [(e.fields["from"]["id"], e.fields["to"]["id"], e.fields["reason"]) for e in ev] == [(1, 2, "path")]


def test_a_carrying_slot_turned_foreign_hands_the_traffic_over_with_line(make):
    w = _two(make)
    w.events("routing").clear()
    w.slot_list = [slot(1, usable=False), slot(2)]
    w.tick("routing.liveness")
    assert w.rt.active().slot == 2, "трафик остался на шлюзе чужой линии"
    ev = _seen(w, SWITCHED)
    assert [(e.fields["from"]["id"], e.fields["to"]["id"], e.fields["reason"]) for e in ev] == [(1, 2, "line")]


def test_no_usable_slot_left_dims_the_marking_and_says_line(make):
    """Намеренное изменение №12: живого своего нет — российский трафик с адреса сервера, слово `line`."""
    w = _two(make, alive=(1,))
    w.events("routing").clear()
    w.slot_list = [slot(1, usable=False), slot(2, usable=False)]
    w.tick("routing.liveness")
    assert w.route.hooks == (), "маркировка не погашена: трафик уходит в шлюз чужой линии"
    ev = _seen(w, DOWN)
    assert [(e.variant, e.fields["slot"]["id"]) for e in ev] == [("line", 1)]
    assert [s["id"] for s in ev[0].fields.get("also") or []] == [2]
    w.tick("routing.liveness")
    assert len(_seen(w, DOWN)) == 1, "«шлюзы требуют обновления» сказано на каждом такте"


def test_a_foreign_line_slot_keeps_its_table_and_policy(make):
    w = _two(make)
    w.slot_list = [slot(1), slot(2, usable=False)]
    w.tick("routing.liveness")
    assert 2 in w.route.slot_routes, "таблица слота чужой линии снята (линк и зонд слотов без пути)"
    assert w.route.ops("route.slot_drop") == []


def test_release_moves_the_traffic_away_and_the_tick_drops_the_slot_table_after_the_commit(make):
    w = _two(make)
    w.rt.release(1)
    assert w.rt.active().slot == 2
    assert "route.slot_drop" not in w.route.ops(), "таблицу снял `release`, а не такт по составу"
    w.slot_list = [s for s in w.slot_list if s.id != 1]
    w.tick("routing.liveness")
    assert 1 not in w.route.slot_routes and "route.slot_drop" in w.route.ops()


def test_release_of_the_last_slot_dims_the_marking(make):
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1}
    w.admin(1)
    w.run_start()
    w.tick("routing.liveness")
    w.slot_list = []
    w.rt.release(1)
    assert w.rt.active().slot is None and w.route.hooks == ()


def test_release_of_the_last_slot_turns_the_feature_off(make):
    """Как в 4.2.0: снят последний шлюз — функция выключена; назначенный позже шлюз не понесёт трафик, пока
    администратор не включит её сам. Уход не последнего слота настройку не трогает."""
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1}
    w.admin(1)
    w.run_start()
    w.tick("routing.liveness")
    w.rt.release(1)                                     # строка слота ещё есть: слоты зовут до её снятия
    assert w.rt.engine().enabled is False, "последний шлюз снят, а функция осталась включённой"


def test_release_of_one_of_two_slots_keeps_the_feature_on(make):
    w = _two(make)
    w.rt.release(1)
    assert w.rt.engine().enabled is True


def test_a_refused_release_leaves_the_slot_as_it_was(make):
    w = _two(make)
    w.route.refuse("route.active_put")
    with pytest.raises(Exception):
        w.rt.release(1)
    assert w.rt.active().slot == 1, "перекладка не удалась, а слот уже снят"


def test_the_slot_policy_is_idempotent(make):
    w = _two(make)
    w.rt.slot_policy_put(SlotRoute(slot=5, link="awg-gw5"))
    w.rt.slot_policy_put(SlotRoute(slot=5, link="awg-gw5"))
    assert w.route.slot_routes[5] == "awg-gw5"


def test_the_ports_of_the_slots_are_the_operations(make):
    w = _two(make)
    assert w.serves("Traffic").active() == 1
    w.serves("Policy").put(SlotRoute(slot=6, link="awg-gw6"))
    assert w.route.slot_routes[6] == "awg-gw6"


def test_the_links_of_the_traffic_accounting(make):
    w = _two(make)
    links = w.serves("Links")
    assert set(links.rf_links()) >= {"awg-gw1", "awg-gw2", "awg-gw"}, "учёт не видит линков слотов и обвязки"
    assert links.rf_on() is True
    assert links.subnets() == ["192.0.2.0/24"]


def test_enabled_put_off_dims_also_the_marked_traffic(make):
    """Договор `enabled_put`: наборы и правила — этим же вызовом, выключение гасит и размеченный трафик;
    рубильник маркировки включает такт живости по замеру (как в 4.2.0)."""
    w = _two(make)
    with w.as_(1):
        got = w.rt.enabled_put(False)
    assert got.enabled is False and got.why == "disabled"
    assert w.route.hooks == () and w.route.rules == (), "выключение не погасило уже размеченный трафик"
    with w.as_(1):
        w.rt.enabled_put(True)
    assert w.route.rules, "включение не поставило правила этим же вызовом"
    for _ in range(3):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert w.route.hooks, "после включения такт живости не поставил рубильник"


def test_the_access_is_not_switched_on_without_slots(make):
    """Шлюзов нет — трафик нести некому: отказ, настройка и хост не тронуты. Иначе главная говорила бы «временно
    недоступен» о доступе, которому не на чем работать."""
    w = make(settings={"app.routing.enabled": False})
    n, ops = len(w.layers["routing"].conf.puts), len(w.route.journal)
    with w.as_(1), pytest.raises(ApiError) as e:
        w.rt.enabled_put(True)
    assert (e.value.name, e.value.data) == ("failed", {"why": "no_slots"})
    assert w.layers["routing"].conf.puts[n:] == [] and w.route.journal[ops:] == []
    with w.as_(1):
        assert w.rt.engine().enabled is False
        assert w.rt.enabled_put(False).enabled is False, "выключение слотов не спрашивает"


def test_the_sync_tick_switches_off_an_access_that_is_left_without_slots(make):
    """Включён, а слотов нет (включили, пока последний уходил; настройка из копии; правка файла): такт выключает, и
    следующий шлюз не понесёт трафик сам. Слот есть, хоть и чужой линии, — не трогает."""
    w = make(settings=dict(ON))
    w.run_start()
    w.tick("routing.sync")
    with w.as_(1):
        assert w.rt.engine().enabled is False
    assert w.layers["routing"].conf.puts[-1] == ("app.routing.enabled", False)
    n = len(w.layers["routing"].conf.puts)
    w.tick("routing.sync")
    assert len(w.layers["routing"].conf.puts) == n, "выключенное выключается снова каждым тактом"


def test_the_sync_tick_keeps_an_access_with_a_slot_of_another_line(make):
    w = make(settings=dict(ON), slots=[slot(1, usable=False)])
    w.run_start()
    w.tick("routing.sync")
    with w.as_(1):
        assert w.rt.engine().enabled is True


def test_a_slot_of_another_release_line_is_enough_to_switch_on(make):
    """Слот чужой линии трафик пока не несёт, но он есть: уход последнего слота считает так же."""
    w = make(settings={"app.routing.enabled": False}, slots=[slot(1, usable=False)])
    with w.as_(1):
        got = w.rt.enabled_put(True)
    assert (got.enabled, got.why) == (True, "no_slots")


def test_a_hand_edit_of_the_enabled_key_reacts(make):
    w = _two(make)
    react = w.built.setting_reacts.get("app.routing.enabled")
    assert react is not None
    w.layers["routing"].conf.change("app.routing.enabled", False)
    react()
    assert w.route.hooks == ()


@pytest.mark.parametrize("code", ["failed", "unavailable"])
def test_a_refused_sync_is_said_once_and_its_return_once(make, code):
    """Отказ и молчание службы хоста (`unavailable`) — одно слово на расхождение, возврат — одно."""
    w = _two(make)
    w.events("routing").clear()
    w.route.refuse("route.domains_put", code, "exit" if code == "failed" else "connect")
    w.tick("routing.sync")
    w.tick("routing.sync")
    failed = _seen(w, APPLY_FAILED)
    assert [(e.fields["op"], e.fields["reason"]) for e in failed] == [("route.domains_put", code)], \
        "отказ применения сказан не один раз"
    w.route.allow("route.domains_put")
    w.tick("routing.sync")
    w.tick("routing.sync")
    assert len(_seen(w, APPLY_BACK)) == 1, "возврат применения сказан не один раз"
    assert len(_seen(w, APPLY_FAILED)) == 1


def test_nothing_is_said_when_the_sync_has_nothing_to_report(make):
    w = _two(make)
    w.events("routing").clear()
    w.tick("routing.sync")
    w.tick("routing.sync")
    assert _seen(w, APPLY_FAILED) == [] and _seen(w, APPLY_BACK) == []


def test_provision_starts_the_job_and_the_tick_waits_for_it(make):
    w = make()
    with w.as_(1):
        assert w.rt.provision().deploy.state == "running"
    want = ("route.provision", "job.wait", "route.provision_result")
    assert [op for op in w.route.ops() if op in want] == ["route.provision"]
    w.tick("routing.provision")
    assert [op for op in w.route.ops() if op in want] == list(want)


def test_a_refused_provision_step_is_named(make):
    w = make()
    w.route.provision_end = ("refused", "no_dnsmasq", "apt")
    with w.as_(1):
        w.rt.provision()
    w.tick("routing.provision")
    with w.as_(1):
        d = w.rt.engine().deploy
    assert (d.state, d.why) == ("failed", "script")
    assert (d.step, d.end, d.ran_why) == ("apt", "refused", "no_dnsmasq")


def test_a_running_provision_is_busy_of_the_host(make):
    w = make()
    w.route.refuse("route.provision", "busy", "job")
    with w.as_(1):
        e = refused(w.rt.provision)
    assert (e.name, e.data.get("via"), e.data.get("code"), e.data.get("why")) == ("unavailable", "core", "busy", "job")


def test_a_probe_now_measures_the_carrying_slot_by_the_users_path(make):
    w = _two(make)
    with w.as_(1):
        got = w.rt.probe()
    assert got is not None and (got.verdict, got.slot) == ("ok", 1)
    marks = [a["mark"] for op, a in w.route.journal if op == "route.probe"]
    assert marks[-1] == 1, "замер «сейчас» шёл не меткой доступа"


def test_a_probe_with_nothing_to_measure_is_none(make):
    w = make(settings=dict(ON))
    with w.as_(1):
        assert w.rt.probe() is None


def test_the_monitor_numbers_follow_the_settings(make):
    w = make(settings={"app.routing.failover.window_samples": 20, "app.routing.failover.min_availability": 75})
    got = w.rt.monitor()
    assert (got.window, got.need) == (20, 5), "сколько неудач делает слот недоступным — не N×(100−порог)/100"


def test_the_engine_without_the_link_of_the_slots_is_not_provisioned(make):
    w = make(settings=dict(ON), base_link=None)
    got = w.rt.engine()
    assert got.working is False and got.why == "not_provisioned"


def test_the_sync_puts_the_sets_before_the_rules_that_name_them(make):
    """Подставная служба хоста отвергает правило на набор, которого нет, и снятие набора под правилом:
    сверка, перепутавшая порядок, встанет отказом применения."""
    w = _two(make)
    p = w.user(700)
    w.dev(p, as_=700)
    w.allow(p)
    w.events("routing").clear()
    w.tick("routing.sync")
    assert _seen(w, APPLY_FAILED) == [], "сверка поставила правило раньше набора или сняла набор под правилом"
    assert w.route.rules, "правил маркировки нет"


def test_a_profile_of_its_own_gets_its_own_sets_and_they_go_with_it(make):
    """Раскладка `vpn_base`, `rt_src`, `vpn_u<N>`, `rt_src_u<N>`; сироты снимаются."""
    w = _two(make)
    p = w.user(700)
    d = w.dev(p, as_=700)
    w.allow(p)
    with w.as_(700):
        w.rt.domains_add(p, ["news.example.org"])
    w.tick("routing.sync")
    own = {n for n in list(w.route.src) + sorted(w.route.dst) if n.endswith(f"_u{p}")}
    assert own, f"у профиля со своим списком нет своих наборов: {sorted(w.route.src)} {sorted(w.route.dst)}"
    with w.as_(700):
        w.rt.domains_clear(p)
        w.devices.remove(d)
    w.tick("routing.sync")
    left = {n for n in list(w.route.src) + sorted(w.route.dst) if n.endswith(f"_u{p}")}
    assert left == set(), "наборы ушедшего профиля остались на хосте"


def test_a_removed_device_is_no_longer_marked_after_the_sync(make):
    w = _two(make)
    p = w.user(700)
    d = w.dev(p, as_=700)
    w.allow(p)
    w.tick("routing.sync")
    addr = w.address(d)
    assert addr in w.route.addresses()
    with w.as_(700):
        w.devices.remove(d)
    w.tick("routing.sync")
    assert addr not in w.route.addresses(), "адрес снятого устройства размечается"


def test_both_interfaces_of_the_moving_window_are_in_the_hooks(make):
    from awgbot.agent.peers.model import Iface
    w = _two(make)
    w.peers.reset("ifaces").answer("ifaces", [
        Iface(name="awg0", role="main", subnet="192.0.2.0/24", port=51820, declared=None),
        Iface(name="awg1", role="moving", subnet="198.51.100.0/24", port=51821, declared=None)])
    w.tick("routing.liveness")
    assert set(w.route.hooks) == {"192.0.2.0/24", "198.51.100.0/24"}, "подсеть окна переезда мимо маркировки"


def _fresh(make) -> World:
    """Слот есть, самопроверка ещё не шла: положительный вердикт договор помнит, отрицательный — перепроверяет
    по сроку, поэтому маскарад задаётся до первой проверки."""
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1}
    return w


def test_a_missing_masquerade_is_a_selfcheck_layer_and_an_unknown_one_is_not(make):
    w = _fresh(make)
    w.nat.reset("covers").answer("covers", False)
    got = w.rt.engine()
    assert (got.working, got.why, got.layer) == (False, "selfcheck", "no_nat"), "нет маскарада — не замечено"
    assert "routing_down" in [r.code for r in w.built.remarks()]


def test_an_unknown_masquerade_is_not_called_missing(make):
    w = _fresh(make)
    w.nat.reset("covers").answer("covers", None)
    got = w.rt.engine()
    assert (got.why, got.layer) == ("selfcheck", "unknown"), "«не узнать» маскарад стало «маскарада нет»"


def test_without_usable_slots_the_tick_sets_up_no_policy_image(make):
    """Без слотов такт образа политики маршрутизации не заводит: образ появляется первой правкой слота."""
    from awgbot.agent.routing.live.tick import POLICY_EVERY
    w = make(settings=dict(ON))
    w.admin(1)
    w.run_start()
    for _ in range(POLICY_EVERY + 1):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    image = {"route.rule_put", "route.active_put", "route.slot_put", "route.slot_drop", "route.clamp_add"}
    # «маршрута нет» (`active_put` без линка) образа не заводит — это снятие, его ждёт пустой состав
    edits = [op for op, a in w.route.journal if op in image and not (op == "route.active_put" and a["link"] is None)]
    assert edits == [], "без слотов такт завёл образ политики"
    assert (w.route.rule, w.route.route, w.route.slot_routes, w.route.hooks) == (False, None, {}, ())
    w.serves("Policy").put(SlotRoute(slot=1, link="awg-gw1"))
    assert w.route.slot_routes == {1: "awg-gw1"}, "правка слота не завела образ"


# ── значения обвязки хоста ───────────────────────────────────────────────────

def _host_puts(w):
    return [args["params"] for op, args in w.route.journal if op == "route.host_put"]


def test_the_start_gives_the_host_the_values_of_their_owners(make):
    """Подсеть и имя — основного интерфейса `peers`, адреса DNS — `resolver.dns_for()` основного интерфейса, адрес резолвера
    администратора — проверенный `admin_addr()`, а не сырое значение настройки."""
    w = make()
    w.run_start()
    (p,) = _host_puts(w)
    assert (str(p.subnet), str(p.iface), str(p.dns1), p.dns2, str(p.admin_dns)) == \
        (str(SUBNET), MAIN, "192.0.2.1", None, ADMIN_ADDR), p


def test_a_changed_subnet_or_address_reaches_the_host_by_the_tick(make):
    w = make()
    w.run_start()
    w.ifaces = [Iface(name="awg1", role="main", subnet="10.9.1.0/24", port=51820, declared=None)]
    w.admin_addr = "10.255.53.54"       # настройка негодна — резолвер стоит на умолчании
    w.tick("routing.host")
    p = _host_puts(w)[-1]
    assert (str(p.subnet), str(p.iface), str(p.admin_dns)) == ("10.9.1.0/24", "awg1", "10.255.53.54"), p


def test_without_a_main_interface_nothing_is_sent(make):
    w = make()
    w.ifaces = []
    w.run_start()
    assert _host_puts(w) == []


def test_provision_sends_the_values_first_and_the_keepalive_of_the_configs(make):
    w = make()
    w.keepalive = "20-40"
    with w.as_(1):
        w.rt.provision()
    ops = [(op, args) for op, args in w.route.journal if op in ("route.host_put", "route.provision")]
    assert [op for op, _ in ops] == ["route.host_put", "route.provision"], ops
    assert ops[1][1] == {"keepalive": "20-40"}, ops


def test_the_sync_and_the_lists_run_first_at_the_start_and_the_feeds_do_not(make):
    jobs = {j.name: j for j in make().built.jobs}
    assert jobs["routing.sync"].at_start is True, "первая сверка маршрутизации — не на старте агента"
    assert jobs["routing.lists"].at_start is True, "пустой кэш списков ждёт полного периода"
    assert not jobs["routing.feeds"].at_start
