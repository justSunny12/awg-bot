"""Слоты шлюзов: таблица вместо флага, миграция,
автомат переключения по слотам, липкость, интервал, холодный старт, пинг."""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.common import config, settings
from awgbot.proto import events as ev
from awgbot.infra import routing
from awgbot.util import timeutil
from tests import eventkit

ADMIN = config.ADMIN_ID


@pytest.fixture()
def two(services, fake_awg, fake_routing, make_active_client, monkeypatch):
    """Админ с двумя машинами в двух слотах; зонды по слоту управляются
    словарём probe[slot] → вердикт."""
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    pi2 = services.add_device(admin.id, "Pi2")
    g1 = services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    g2 = services.db.gateway_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    probe = {1: "ok", 2: "ok"}
    monkeypatch.setattr(services, "_probe_slot", lambda g, active=False: probe[g.id])
    monkeypatch.setattr(services, "_rt_standby_interval", lambda: 0)   # зонд резерва каждый такт
    monkeypatch.setattr(services, "_rt_window_size", lambda: 10)        # боевое окно: 10 замеров, порог 5
    switched = []
    monkeypatch.setattr(routing.marking, "switch_active", lambda iface: switched.append(iface))
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    services.probe, services.switched = probe, switched
    return admin, g1, g2


def _settle(services):
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()


def _port_said(services) -> list:
    """Сверка порта линка с живым конфигом — и события, которые она выпустила (забираются)."""
    eventkit.take(services)
    assert services.gateway_sync_link_ports() == [], "о порте — событием очереди, не уведомлением"
    return eventkit.take(services)


def _mail_now(e) -> bool:
    """Письмом сразу при сетевом отказе канала — по каталогу (прежний признак «критичное»)."""
    from awgbot.proto import events_load
    return events_load.catalog()[e.kind].resolved(e.variant).mail_now


# ── БД ───────────────────────────────────────────────────────────────────────

def test_slot_table_replaces_the_flag(services, make_active_client):
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    a = services.add_device(admin.id, "a"); b = services.add_device(admin.id, "b")
    g = services.db.gateway_add(a.device_id, "awglink", 443, "10.99.99.0/30")
    assert g.id == 1 and g.preferred == 1, "первый слот — предпочтительный сам"
    assert services.db.get_device(a.device_id).is_gateway == 1
    assert services.db.gateway_by_device(a.device_id).id == 1
    g2 = services.db.gateway_add(b.device_id, "awglink2", 8443, "10.99.99.4/30")
    assert g2.id == 2 and g2.preferred == 0
    services.db.gateway_update(2, lan_subnets=["192.168.2.0/24"], label="дача 2")
    assert services.db.gateway(2).lan_subnets == ["192.168.2.0/24"]
    assert services.db.gateway(2).label == "дача 2"
    services.db.gateway_set_preferred(2)
    assert [x.id for x in services.db.gateways()] == [2, 1]
    with pytest.raises(sqlite3.IntegrityError):
        services.db.gateway_add(a.device_id, "awglink3", 9443, "10.99.99.8/30")
    services.db.gateway_delete(1)
    assert services.db.get_device(a.device_id).is_gateway == 0
    with pytest.raises(ValueError):
        services.db.gateway_update(2, link_if="x")


# ── назначение второго слота ─────────────────────────────────────────────────

def test_removing_the_second_slot_rolls_back_its_own_link(services, make_active_client, monkeypatch, fake_routing):
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi"); pi2 = services.add_device(admin.id, "Pi2")
    runs = []
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: runs.append((mode, dict(env or {}))))
    services.gateway_slot_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    services.gateway_slot_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    assert services.gateway_candidates() == []
    assert services.active_gateway().id == 1, "активный — первый"
    # снять второй — rollback своего линка, первый жив
    prev = services.agent.mark.remove_slot(2)
    assert prev.id == pi2.device_id and runs[-1][0] == "--rollback" and runs[-1][1]["LINK_IF"] == "awglink2"
    assert [g.id for g in services.db.gateways()] == [1]


def test_removing_the_active_slot_hands_traffic_to_the_other(two, services, monkeypatch):
    admin, g1, g2 = two
    store = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    services.agent.mark.remove_slot(1)
    assert services.active_gateway().id == 2 and services.switched == ["awglink2"]
    assert "app.routing.enabled" not in store, "резерв есть — функцию не выключаем"
    services.agent.mark.remove_slot(2)
    assert store.get("app.routing.enabled") is False and services.active_gateway() is None


# ── автомат ──────────────────────────────────────────────────────────────────

def test_failover_switches_after_threshold_and_stays(two, services):
    """Активный лежит порог тактов, резерв в порядке → переключение без
    снятия маркировки; оживший прежний остаётся в резерве (липкость)."""
    admin, g1, g2 = two
    _settle(services)
    assert services.active_gateway().id == 1 and services.db.get_state(services._RT_LINK_KEY) == "1"
    services.probe[1] = "down"
    notes = []
    for _ in range(services._rt_fail_need()):
        notes += services.routing_liveness_tick()
    assert services.active_gateway().id == 2 and services.switched == ["awglink2"]
    assert services.db.get_state(services._RT_LINK_KEY) == "1", "маркировка не снималась ни на такт"
    assert notes == [], "переключение — событием очереди"
    [moved] = eventkit.take(services)
    assert moved.name == ev.evt_regionalRouting_gateway_switched and "Pi2" in moved.fields["to"]["name"]
    assert moved.urgency == "normal" and not _mail_now(moved), "переехали на резерв — люди с РФ-адресом, это не авария"
    # прежний ожил — остаётся в резерве, одно письмо
    services.probe[1] = "ok"
    for _ in range(services._RT_UP_STREAK):
        assert services.routing_liveness_tick() == []
    assert services.active_gateway().id == 2, "липкость: обратно не возвращаемся"
    assert [e.name for e in eventkit.take(services)] == [ev.evt_regionalRouting_standby_up]
    assert services.routing_liveness_tick() == [] and eventkit.queued(services) == []


def test_failover_needs_a_healthy_candidate_else_degrades(two, services):
    admin, g1, g2 = two
    _settle(services)
    services.probe[1] = services.probe[2] = "down"
    eventkit.take(services)
    notes = []
    for _ in range(services._rt_fail_need()):
        notes += services.routing_liveness_tick()
    assert services.active_gateway().id == 1 and services.switched == []
    assert services.db.get_state(services._RT_LINK_KEY) == "0", "гашение, как без резерва"
    assert notes == [], "недоступность — событием очереди"
    down = eventkit.queued(services, ev.evt_regionalRouting_unavailable)
    assert [e.name for e in down] == [ev.name(ev.evt_regionalRouting_unavailable, "gateway_down")] and _mail_now(down[0])
    assert down[0].urgency == "normal" and down[0].fields["slot"]["id"] == 1
    assert [g["id"] for g in down[0].fields["also"]] == [2], "резервный слот не назван лежащим"
    # резерв ожил — вытаскивает из деградации
    services.probe[2] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 2 and services.db.get_state(services._RT_LINK_KEY) == "1"


def test_second_switch_within_the_interval_is_refused(two, services):
    admin, g1, g2 = two
    _settle(services)
    services.probe[1] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 2
    services.probe[1] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    services.probe[2] = "down"
    eventkit.take(services)
    notes = []
    for _ in range(services._rt_fail_need()):
        notes += services.routing_liveness_tick()
    assert services.active_gateway().id == 2, "второе переключение подряд не делаем"
    assert services.db.get_state(services._RT_LINK_KEY) == "0"
    assert notes == []
    refused = eventkit.queued(services, ev.evt_regionalRouting_unavailable)
    assert [e.name for e in refused] == [ev.name(ev.evt_regionalRouting_unavailable, "switch_refused")]
    assert refused[0].fields["slot"]["id"] == 2 and refused[0].fields["minutes"] >= 1
    # интервал прошёл — можно
    old = timeutil.to_iso(timeutil.now() - __import__("datetime").timedelta(minutes=30))
    services.db.set_state(services._RT_SWITCHED_KEY, old)
    services.routing_liveness_tick()
    assert services.active_gateway().id == 1


def test_failover_can_be_switched_off(two, services, monkeypatch):
    admin, g1, g2 = two
    real = settings.get_bool
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: False if k == "app.routing.failover.enabled" else real(k, d))
    _settle(services)
    services.probe[1] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 1 and services.db.get_state(services._RT_LINK_KEY) == "0"


def test_standby_outage_is_announced_late_and_quietly(two, services):
    admin, g1, g2 = two
    _settle(services)
    services.probe[2] = "down"
    for _ in range(services._rt_window_size() * 2):
        assert services.routing_liveness_tick() == []
    assert services.active_gateway().id == 1 and services.db.get_state(services._RT_LINK_KEY) == "1"
    [down] = eventkit.take(services)
    assert down.name == ev.evt_regionalRouting_standby_down and not _mail_now(down)
    assert (down.fields["slot"]["id"], down.fields["active"]["id"]) == (2, 1)
    assert services.routing_liveness_tick() == [] and eventkit.queued(services) == []
    services.probe[2] = "ok"
    for _ in range(services._RT_UP_STREAK):
        assert services.routing_liveness_tick() == []
    assert [e.name for e in eventkit.take(services)] == [ev.evt_regionalRouting_standby_up]


def test_manual_switch_ignores_thresholds_and_the_interval(two, services):
    admin, g1, g2 = two
    _settle(services)
    services.gateway_switch(2, manual=True)
    assert services.active_gateway().id == 2 and services.switched == ["awglink2"]
    assert services.db.get_state(services._RT_SWITCHED_KEY) is None, "ручное — не в интервал автомата"
    services.gateway_switch(1, manual=True)
    assert services.active_gateway().id == 1
    assert services.gateway_switch(1, manual=True).id == 1 and services.switched == ["awglink2", "awglink"]


def test_a_manual_switch_during_the_automatic_one_waits_or_is_refused_not_interleaved(two, services, monkeypatch):
    """Такт переключает автоматом (маршрут + запись активного), рука жмёт «переключить»
    в тот же момент из другого потока: под общим замком кнопка ждёт SWITCH_WAIT_S и
    отказывает текстом (снятие слота — ждёт сколько надо), а не кладёт свой маршрут и
    запись вразнобой с тактом — иначе state называл один слот, а маршрут вёл в другой."""
    import threading
    from awgbot.domain.services.types import ServiceError
    admin, g1, g2 = two
    _settle(services)
    services.probe[1] = "down"
    for _ in range(services._rt_fail_need() - 1):
        services.routing_liveness_tick()
    paused, go = threading.Event(), threading.Event()

    def slow_switch(iface):
        services.switched.append(iface)
        if threading.current_thread().name == "tick":
            paused.set()
            go.wait(5)
    monkeypatch.setattr(routing.marking, "switch_active", slow_switch)
    monkeypatch.setattr(services, "SWITCH_WAIT_S", 0.2)
    tick = threading.Thread(target=services.routing_liveness_tick, name="tick")
    tick.start()
    assert paused.wait(5), "такт не дошёл до переключения"
    with pytest.raises(ServiceError, match="автоматическое переключение"):
        services.gateway_switch(1, manual=True)
    waited = {}
    hand = threading.Thread(target=lambda: waited.setdefault("gw", services.gateway_switch(1, manual=True, wait=True)))
    hand.start()
    hand.join(0.3)
    assert hand.is_alive(), "снятие слота не дождалось такта — переключило посреди автомата"
    go.set()
    tick.join(10)
    hand.join(10)
    assert waited["gw"].id == 1 and services.active_gateway().id == 1
    assert services.switched == ["awglink2", "awglink"], services.switched


def test_a_hand_switch_during_the_probes_is_not_overridden_by_the_tick(two, services):
    """Рука переключила на резерв, пока такт мерил (активный на входе такта — прежний):
    решение по прежнему активному устарело — такт этим разом не переключает и не
    объявляет «переключён», следующий меряет новые роли."""
    admin, g1, g2 = two
    _settle(services)
    services.probe[1] = "down"
    for _ in range(services._rt_fail_need() - 1):
        services.routing_liveness_tick()
    done = {}

    def probe(g, active=False):
        if g.id == 1 and "hand" not in done:
            done["hand"] = services.gateway_switch(2, manual=True)
        return services.probe[g.id]
    services._probe_slot = probe
    notes = services.routing_liveness_tick()
    assert services.active_gateway().id == 2 and services.switched == ["awglink2"], services.switched
    assert services.db.get_state(services._RT_SWITCHED_KEY) is None, "такт записал автоматическое переключение поверх ручного"
    assert not eventkit.of(notes, ev.evt_regionalRouting_gateway_switched), [n.text for n in notes]
    assert not eventkit.queued(services, ev.evt_regionalRouting_gateway_switched), "о ручном переключении — автоматом"
    services._probe_slot = lambda g, active=False: services.probe[g.id]
    _settle(services)
    assert services.active_gateway().id == 2, "следующие такты увели трафик с выбранного рукой слота"


def test_a_hand_switch_during_the_probes_announces_by_the_new_active(two, services, fake_routing):
    """Рука увела трафик с падающего шлюза, пока такт мерил: этот такт добирает
    порог недоступности прежнего активного — но тот уже резерв. Объявления и
    рубильник маркировки — по активному после зондов (по факту смены): алерта
    «шлюз недоступен» о прежнем нет, маркировка не гаснет из-за его вердикта.
    Цена ошибки — критичный алерт об аварии, которую админ только что сам обошёл,
    и люди без РФ-доступа на живом шлюзе до следующего такта."""
    admin, g1, g2 = two
    _settle(services)
    services.probe[1] = "down"
    for _ in range(services._rt_fail_need() - 1):
        assert not services.routing_liveness_tick(), "алерт раньше порога"
    assert fake_routing.marking is True
    done = {}

    def probe(g, active=False):
        if g.id == 1 and "hand" not in done:
            done["hand"] = services.gateway_switch(2, manual=True)
        return services.probe[g.id]
    services._probe_slot = probe
    notes = services.routing_liveness_tick()
    assert services.active_gateway().id == 2
    assert notes == [], [n.text for n in notes]
    assert fake_routing.marking is True, "маркировку погасил вердикт прежнего активного"
    assert services.db.get_state(services._rt_keys(1)[1]) != "1", "прежний активный помечен объявленным"
    # такт без руки: роли новые, прежний — резерв, о нём молчат до «молчит всё окно»
    services._probe_slot = lambda g, active=False: services.probe[g.id]
    assert not [n for n in services.routing_liveness_tick() if n.critical]


def test_ping_cache_is_invalidated_when_the_host_falls(two, services, monkeypatch):
    admin, g1, g2 = two
    monkeypatch.setattr(routing.probes, "ping_peer", lambda iface="", **k: 43)
    monkeypatch.setattr(routing.probes, "link_peer_endpoint", lambda iface="": "198.51.100.7" if iface == "awglink2" else None)
    assert services.gateway_ping(2) == 43 and services.gateway_ping_cached(2)[0] == 43
    assert services.gateway_screen_state(2)["ping_ms"] == 43
    assert services.gateway_external_ip(2) == "198.51.100.7" and services.gateway_external_ip(1) is None
    _settle(services)
    services.probe[2] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert services.gateway_ping_cached(2) is None, "хост упал — пинг устарел"
    monkeypatch.setattr(routing.probes, "ping_peer", lambda iface="", **k: None)
    assert services.gateway_ping(2) is None
    monkeypatch.setattr(routing.probes, "ping_peer", lambda iface="", **k: 1200)
    services._gw_ping_forget(2)
    assert services.gateway_screen_state(2)["ping_ms"] == 1200
    from awgbot.bot import texts
    assert texts.ping_fmt(43) == "43 мс" and texts.ping_fmt(1200) == "1,2 с"
    assert texts.ping_fmt(1250) == "1,25 с" and texts.ping_fmt(2000) == "2 с", "две значащие, хвостовые нули долой"


# ── холодный старт ───────────────────────────────────────────────────────────

def test_cold_start_prefers_the_preferred_slot_only_when_the_host_rebooted(two, services, monkeypatch):
    """Холодный старт — по boot_id ядра: первый такт живости стартует раньше
    этой проверки, и по последнему такту его не отличить; аптайм дрожит."""
    from awgbot.infra import bootid
    admin, g1, g2 = two
    services.db.set_state(services._RT_ACTIVE_KEY, "2")
    services.db.set_state(services._RT_BOOT_KEY, "boot-a")
    services.routing_liveness_tick()                       # такт уже был — не помеха
    # тёплый: тот же boot_id — сохранённый активный
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=None: "boot-a")
    assert services.routing_cold_start().id == 2 and services.switched == []
    # холодный: хост перезагрузился — предпочтительный (слот 1), он отвечает
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=None: "boot-b")
    assert services.routing_cold_start().id == 1 and services.switched == ["awglink"]
    assert services.db.get_state(services._RT_BOOT_KEY) == "boot-b"
    # тот же boot_id второй раз — уже тёплый
    services.db.set_state(services._RT_ACTIVE_KEY, "2")
    assert services.routing_cold_start().id == 2

    def cold():                                            # «хост перезагрузился» заново
        services.db.set_state(services._RT_BOOT_KEY, "boot-a")
    # холодный, предпочтительный молчит → сохранённый (2) отвечает
    cold(); services.db.set_state(services._RT_ACTIVE_KEY, "2")
    services.probe[1] = "down"
    assert services.routing_cold_start().id == 2
    # все молчат → предпочтительный всё равно
    cold(); services.probe[2] = "down"
    assert services.routing_cold_start().id == 1
    # предпочтительного нет — сохранённый
    cold(); services.db.gateway_set_preferred(None)
    services.db.set_state(services._RT_ACTIVE_KEY, "2")
    assert services.routing_cold_start().id == 2


def test_startup_warnings_name_the_slot(two, services):
    admin, g1, g2 = two
    assert services.routing_startup_warnings() == []
    services.probe[2] = "down"
    warns = services.routing_startup_warnings()
    assert len(warns) == 1 and warns[0].startswith("Резервный шлюз") and "Pi2" in warns[0]
    services.probe[1] = "down"
    warns = services.routing_startup_warnings()
    assert len(warns) == 1 and "NASPi и Pi2 не отвечают" in warns[0], "оба лежат — одной строкой"
    services.probe[2] = "ok"
    warns = services.routing_startup_warnings()
    assert len(warns) == 1 and warns[0].startswith("Шлюз ") and "NASPi" in warns[0] and "на старте" in warns[0]


def test_lan_subnets_are_parsed_and_the_same_subnet_is_no_conflict(two, services, fake_routing):
    """Одна и та же подсеть у двух слотов — не конфликт: снаружи шлюза сеть
    видна по адресам в туннеле, у каждого слота свои; маршрута «достаётся
    первому» больше нет, обе подсети — в таблице."""
    admin, g1, g2 = two
    res = services.agent.mark.set_lan_subnets(1, "192.168.1.0/24, мусор 10.8.1.0/24 10.99.99.0/30 2001:db8::/64")
    assert res["kept"] == ["192.168.1.0/24"] and "conflict" not in res
    assert res["twins"] == [("192.168.1.0/24", "10.240.1.0/24")]
    reasons = dict(res["rejected"])
    assert "мусор" in reasons and "10.8.1.0/24" in reasons and "10.99.99.0/30" in reasons
    res = services.agent.mark.set_lan_subnets(2, "192.168.1.1/24")
    assert res["kept"] == ["192.168.1.0/24"] and "conflict" not in res
    assert res["twins"] == [("192.168.1.0/24", "10.241.1.0/24")]
    assert services.agent.mark.slots_policy() == [(1, "awglink"), (2, "awglink2")]
    assert "10.240.1.0/24 : 192.168.1.0/24, 10.241.1.0/24 : 192.168.1.0/24" in fake_routing.lanmap
    assert services.agent.mark.set_lan_subnets(2, "—")["kept"] == []
    assert "10.241.1.0/24" not in fake_routing.lanmap
    services.agent.mark.set_label(2, "  дача   2  очень длинная подпись сверх меры")
    assert services.db.gateway(2).label == "дача 2 очень длинная"


def test_standby_is_probed_rarely_and_lives_by_handshake_in_between(two, services, monkeypatch):
    """Маячок наружу с локального адреса каждые полминуты — сигнатура: резерв
    зондируется редко, с джиттером; между зондами живость — по хендшейку."""
    admin, g1, g2 = two
    monkeypatch.setattr(services, "_rt_standby_interval", lambda: 5)
    probes = []
    monkeypatch.setattr(services, "_probe_slot", lambda g, active=False: probes.append(g.id) or "ok")
    ages = {"awglink2": 30}
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda iface="": ages.get(iface))
    for _ in range(services._RT_UP_STREAK + 2):
        services.routing_liveness_tick()
    assert probes.count(2) == 1, "резерв зондирован один раз, дальше — по хендшейку"
    assert probes.count(1) == services._RT_UP_STREAK + 2, "активный — каждый такт"
    st = next(x for x in services.gateway_states() if x["gateway"].id == 2)
    assert st["link_ok"], "хендшейк свежий, последний зонд прошёл — резерв в порядке"
    ages["awglink2"] = 600                                  # хендшейк протух
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    st = next(x for x in services.gateway_states() if x["gateway"].id == 2)
    assert not st["link_ok"] and probes.count(2) == 1, "без хендшейка резерв мёртв без единого зонда"


# ── живость активного слота: сначала улики, потом зонд ───────────────────────
# Зонд активного слота — коннект с адреса ВПС в одну и ту же цель каждые
# полминуты: сам по себе сигнатура. Поэтому он последний довод, а первый —
# счётчики линка, которые не стоят ни одного пакета наружу.

def _probe_log(services, monkeypatch) -> list:
    """Журнал зондов по слотам; вердикт — прежний, из services.probe."""
    probes: list = []
    monkeypatch.setattr(services, "_probe_slot",
                        lambda g, active=False: probes.append(g.id) or services.probe[g.id])
    return probes


def test_return_traffic_proves_the_path_and_costs_no_probe(two, services, fake_routing, monkeypatch):
    """Обратный трафик пользователей через линк — доказательство пути ВПС → шлюз →
    интернет → обратно, и оно сильнее зонда: зонд стучится в одну цель на 53-м
    порту, а это сессии живых людей. Пока rx растёт, наружу не уходит ни одного
    пакета — и «лежит» по зонду не имеет силы против того, что уже ходит.
    """
    _settle(services)
    probes = _probe_log(services, monkeypatch)
    fake_routing.link_rx_step = 1 << 20          # ответы пользователям идут через линк
    services.probe[1] = "down"                   # зонд, если бы его позвали, соврал бы
    notes = []
    for _ in range(services._rt_fail_need() + 3):
        notes += services.routing_liveness_tick()
    assert 1 not in probes, "путь доказан уликами — зондировать наружу незачем"
    assert services.active_gateway().id == 1 and services.switched == [], (
        "шлюз, через который прямо сейчас ходит трафик, не подменяют резервом")
    assert services.db.get_state(services._RT_LINK_KEY) == "1", "маркировка не снималась"
    assert notes == [], "сообщать людям нечего: ничего не сломалось"


def test_demand_without_answers_is_probed_every_tick(two, services, fake_routing, monkeypatch):
    """Пользователи шлют в линк (tx растёт), обратно тихо — это худший случай: у
    шлюза лёг аплинк или слетел форвардинг, и люди прямо сейчас сидят без
    интернета. Тут экономить на зондах нельзя: проверяем каждый такт и
    переключаемся в тот же срок, что и до реформы."""
    _settle(services)
    probes = _probe_log(services, monkeypatch)
    fake_routing.link_tx_step, fake_routing.link_rx_step = 1 << 20, 0
    services.probe[1] = "down"
    need = services._rt_fail_need()
    for _ in range(need):
        services.routing_liveness_tick()
    assert probes.count(1) == need, "спрос без ответа проверяется каждый такт"
    assert services.active_gateway().id == 2, "и отказ замечен в прежний срок"


def test_idle_link_is_probed_rarely_and_lives_by_the_cached_verdict(two, services, fake_routing, monkeypatch):
    """Через линк не ходит никто: ни спроса, ни улик. Зонд тут никого не
    спасает (ответа не ждут), а коннект раз в полминуты с адреса ВПС в одну и
    ту же цель — сигнатура. Растягиваем такт до probe_seconds ×
    probe_idle_multiplier, между зондами держим прошлый вердикт.
    """
    import random
    import time as _time
    clock = {"t": 10_000.0}
    monkeypatch.setattr(_time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(random, "uniform", lambda a, b: 1.0)   # джиттер прочь — считаем такты
    _settle(services)                                          # такт зонда 30 с, простой — 10 × 30 = 300 с
    fake_routing.link_rx_step = fake_routing.link_tx_step = 0   # тишина в обе стороны
    probes = _probe_log(services, monkeypatch)
    services.probe[1] = "down"                                 # зонд, когда дойдёт дело, скажет «лежит»

    def tick():
        clock["t"] += 30
        return services.routing_liveness_tick()

    for _ in range(9):
        tick()
    assert probes.count(1) == 0, "первые 4,5 минуты простоя — ни одного пакета наружу"
    assert services.db.get_state(services._RT_LINK_KEY) == "1", (
        "между зондами живость держат кэш вердикта и свежий хендшейк")
    tick()                                                     # 300 с с прошлого зонда — как у резерва
    assert probes.count(1) == 1, "по истечении растянутого такта зонд всё-таки идёт"
    for _ in range(3):
        tick()
    assert probes.count(1) == 1, "свежий вердикт держится тем же кэшем — следом не зондируем"
    assert services.active_gateway().id == 1 and services.switched == [], (
        "одного неуспешного замера в окне для переключения мало, как и раньше")


def test_zero_idle_multiplier_brings_the_probe_back_to_every_tick(two, services, fake_routing, monkeypatch):
    """Рычаг на случай разбора в бою: 0 в конфиге возвращает прежнее поведение —
    зонд каждый такт, даже когда через линк никто не ходит."""
    real = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None:
                        0 if k == "app.routing.probe_idle_multiplier" else real(k, d))
    _settle(services)
    fake_routing.link_rx_step = fake_routing.link_tx_step = 0
    probes = _probe_log(services, monkeypatch)
    for _ in range(4):
        services.routing_liveness_tick()
    assert probes.count(1) == 4, "с нулевым множителем растяжки нет"


def test_idle_link_with_a_stale_handshake_falls_without_a_probe(two, services, fake_routing, monkeypatch):
    """Шлюз замолчал совсем: трафика нет и хендшейка нет дольше, чем keepalive
    может объяснить. Кэшированный «в порядке» тут держать нельзя — иначе
    отвалившийся шлюз выглядел бы живым до следующего растянутого такта.
    Приговор выносится локально, без единого пакета наружу."""
    _settle(services)
    fake_routing.link_rx_step = fake_routing.link_tx_step = 0
    probes = _probe_log(services, monkeypatch)
    ages = {"awglink": 600, "awglink2": 30}
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda iface="": ages.get(iface))
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert probes.count(1) == 0, "протухший хендшейк — приговор без зонда"
    assert services.active_gateway().id == 2, "и повод переложить трафик на резерв"


def test_counters_going_backwards_are_a_link_restart_not_an_outage(two, services, fake_routing, monkeypatch):
    """awg-quick перезапустили — счётчики пошли с нуля. Разница «ушла вниз» не
    улика ни в какую сторону: базу снимаем заново зондом. Считать это отвалом
    значило бы переложить трафик на резерв после обычного реассерта линка."""
    _settle(services)
    fake_routing.link_rx_step = 1 << 20
    probes = _probe_log(services, monkeypatch)
    services.routing_liveness_tick()
    assert probes.count(1) == 0, "трафик ходит — зонда нет"
    fake_routing.link_rx = fake_routing.link_tx = 0             # линк перезапустили
    fake_routing.link_rx_step = fake_routing.link_tx_step = 0
    services.routing_liveness_tick()
    assert probes.count(1) == 1, "после сброса счётчиков базу снимает зонд"
    assert services.db.get_state(services._RT_LINK_KEY) == "1" and services.switched == [], (
        "перезапуск линка — не отвал шлюза")
    fake_routing.link_rx_step = 1 << 20                          # трафик пошёл от новой базы
    services.routing_liveness_tick()
    assert probes.count(1) == 1, "новая база принята — снова хватает улик"


def test_switching_to_the_standby_forgets_the_evidence_of_both_slots(two, services, fake_routing, monkeypatch):
    """После переключения роли поменялись, а снятые счётчики и кэш вердикта
    относятся к прежнему миру. Не забыть их — значит вернувшийся в активные
    слот примет за улику рост, случившийся, пока он был резервом, и первый же
    такт в новой роли соврёт «в порядке» про лежащий шлюз."""
    _settle(services)
    probes = _probe_log(services, monkeypatch)
    services.probe[1] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 2, "переключились на резерв"
    # через нового активного пошёл трафик — счётчики линка растут
    fake_routing.link_rx_step, fake_routing.link_tx_step = 1 << 20, 0
    for _ in range(3):
        services.routing_liveness_tick()
    # интервал автомата прошёл, слот 2 лёг, слот 1 отвечает — возвращаемся
    services.db.set_state(services._RT_SWITCHED_KEY,
                          timeutil.to_iso(timeutil.now() - __import__("datetime").timedelta(minutes=30)))
    services.probe[1], services.probe[2] = "ok", "down"
    fake_routing.link_rx_step, fake_routing.link_tx_step = 0, 1 << 20
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 1, "автомат вернул трафик на оживший слот"
    services.probe[1] = "down"                     # слот 1 лёг сразу после возвращения
    fake_routing.link_rx_step, fake_routing.link_tx_step = 1 << 20, 0
    before = probes.count(1)
    services.routing_liveness_tick()
    assert probes.count(1) == before + 1, (
        "база снята для прежней роли — первый такт в новой обязан начаться с зонда")


def test_manual_switch_to_a_dead_gateway_holds_the_automaton(two, services):
    """Админ переложил трафик на лежащий шлюз — значит, так надо: автомат не
    возвращает. Ожил и упал снова — автомат переключает, как обычно."""
    admin, g1, g2 = two
    _settle(services)
    services.probe[2] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    services.gateway_switch(2, manual=True)
    assert services.db.get_state(services._RT_HOLD_KEY) == "2"
    for _ in range(services._rt_fail_need() + 2):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 2, "удержание: автомат не перекладывает обратно"
    assert services.db.get_state(services._RT_LINK_KEY) == "0"
    services.probe[2] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    assert services.db.get_state(services._RT_HOLD_KEY) == "", "ожил — удержание снято"
    services.probe[2] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 1, "упал снова — автомат переключил на живой"
    # ручное на ЖИВОЙ (три хороших) — удержания нет
    services.probe[2] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    services.gateway_switch(2, manual=True)
    assert services.db.get_state(services._RT_HOLD_KEY) == ""


def test_fresh_standby_shows_link_check_until_three_good(two, services):
    from awgbot.bot import texts
    admin, g1, g2 = two
    st = next(x for x in services.gateway_states() if x["gateway"].id == 2)
    assert texts.slot_status(st) == "🟡 Резерв, проверка связи"
    _settle(services)
    st = next(x for x in services.gateway_states() if x["gateway"].id == 2)
    assert texts.slot_status(st) == "🟢 Резерв"
    services.probe[2] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    st = next(x for x in services.gateway_states() if x["gateway"].id == 2)
    assert texts.slot_status(st).startswith("🔴 Резерв, ") and texts.slot_status(st).endswith(" мин"), \
        texts.slot_status(st)


def test_first_tick_lays_slot_policy_before_probing(two, services, monkeypatch):
    """Без правила по метке зонд резерва ушёл бы через основную таблицу ВПС и
    «прошёл» при мёртвом линке: первый такт ставит обвязку слотов до зондов."""
    admin, g1, g2 = two
    order = []
    monkeypatch.setattr(services, "_ensure_gateway_policy", lambda: order.append("policy"))
    monkeypatch.setattr(services, "_probe_slot", lambda g, active=False: order.append(f"probe{g.id}") or "ok")
    services.routing_liveness_tick()
    assert order[0] == "policy" and {"probe1", "probe2"} <= set(order[1:])


def test_standby_needs_a_fresh_handshake_even_when_its_probe_passes(two, services, monkeypatch):
    """Зонд прошёл, а хендшейка нет — путь ушёл мимо линка: такой резерв
    нагрузку не примет и кандидатом не считается."""
    admin, g1, g2 = two
    monkeypatch.setattr(services, "_rt_standby_interval", lambda: 5)
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda iface="": None)
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    st = next(x for x in services.gateway_states() if x["gateway"].id == 2)
    assert not st["link_ok"]
    services.probe[1] = "down"
    for _ in range(services._rt_fail_need()):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 1, "на резерв без хендшейка не переключаемся"


def test_link_changes_refresh_the_host_firewall_and_clear_the_hold(services, make_active_client, monkeypatch, fake_routing):
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi"); pi2 = services.add_device(admin.id, "Pi2")
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    monkeypatch.setattr(routing.marking, "switch_active", lambda iface: None)
    refreshed = []
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: refreshed.append(1))
    services.gateway_slot_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    services.gateway_slot_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    services.db.set_state(services._RT_HOLD_KEY, "2")
    services.agent.mark.remove_slot(2)
    assert refreshed == [1] and services.db.get_state(services._RT_HOLD_KEY) == ""


def test_switch_on_the_third_failure_in_a_sliding_window(two, services, monkeypatch):
    """Боевое окно: 10 замеров (5 мин), порог 50 % → пятый неуспешный в окне,
    подряд или вразнобой, переключает сразу; замеры старше окна не считаются."""
    admin, g1, g2 = two
    monkeypatch.setattr(services, "_rt_window_size", lambda: 10)
    _settle(services)
    services.probe[1] = "down"
    for _ in range(4):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 1, "четыре неудачи — ещё нет"
    assert services.db.get_state(services._RT_LINK_KEY) == "1", "и маркировка на месте: одно окно на всё"
    services.routing_liveness_tick()
    assert services.active_gateway().id == 2, "пятая — переключение сразу"
    assert services.db.get_state(services._RT_LINK_KEY) == "1", "маркировка не снималась ни на такт"
    # обратно, руками; вразнобой: плохой, хороший, … — пятая неудача на девятом замере
    services.probe[1] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    services.gateway_switch(1, manual=True)
    services.db.set_state(services._RT_SWITCHED_KEY, "")
    for v in ["down", "ok", "down", "ok", "down", "ok", "down", "ok"]:
        services.probe[1] = v
        services.routing_liveness_tick()
    assert services.active_gateway().id == 1
    services.probe[1] = "down"
    services.routing_liveness_tick()
    assert services.active_gateway().id == 2, "пятая неудача за пять минут — переключение"
    # окно скользит: четыре неудачи, потом девять хороших, потом одна — в окне только одна
    services.probe[1] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    services.gateway_switch(1, manual=True)
    services.db.set_state(services._RT_SWITCHED_KEY, "")
    for v in ["down"] * 4 + ["ok"] * 9 + ["down"]:
        services.probe[1] = v
        services.routing_liveness_tick()
    assert services.active_gateway().id == 1, "старые неудачи выпали из окна"


def test_switch_starts_the_new_active_with_a_clean_window(two, services, monkeypatch):
    """У резерва в окне могли быть неудачи: после переключения они не должны
    тут же тянуть трафик обратно — окно нового активного начинается заново."""
    admin, g1, g2 = two
    monkeypatch.setattr(services, "_rt_window_size", lambda: 10)
    _settle(services)
    services.probe[2] = "down"
    for _ in range(4):
        services.routing_liveness_tick()                   # четыре неудачи резерва в окне
    services.probe[2] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    services.probe[1] = "down"
    for _ in range(5):
        services.routing_liveness_tick()
    assert services.active_gateway().id == 2
    services.db.set_state(services._RT_SWITCHED_KEY, "")                 # интервал не мешает
    services.probe[1] = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    services.probe[2] = "down"
    services.routing_liveness_tick()
    assert services.active_gateway().id == 2, "одна неудача после переключения — не пятая"


def test_a_hand_changed_port_of_a_fresh_slot_asks_to_put_it_back(
        services, make_active_client, monkeypatch, tmp_path, fake_routing):
    """Порт линка меняют руками на ВПС (ListenPort + перезапуск линка), а
    агент слота ещё не выходил на связь: файла перевыпуска больше нет — как
    и у агента с документом, слот держит согласованный порт, файервол не
    трогается, уведомление просит вернуть прежний ListenPort."""
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    services.db.gateway_add(pi.device_id, "awglink", 47231, "10.99.99.0/30", slot_id=1)
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    refreshed = []
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: refreshed.append(1))
    assert _port_said(services) == [], "конфига нет — не трогаем"
    (tmp_path / "awglink.conf").write_text("[Interface]\nAddress = 10.99.99.1/30\nListenPort = 47231\n")
    assert _port_said(services) == [] and refreshed == []
    (tmp_path / "awglink.conf").write_text("[Interface]\nAddress = 10.99.99.1/30\nListenPort = 443\n")
    notes = _port_said(services)
    assert services.db.gateway(1).link_port == 47231 and refreshed == []
    assert [e.kind for e in notes] == [ev.evt_gateway_link_port_changed_outside]
    assert (notes[0].fields["port"], notes[0].fields["agreed"], notes[0].fields["iface"]) == (443, 47231, "awglink")
    assert notes[0].actions == (), "под уведомлением кнопка перевыпуска"
    assert _port_said(services) == [], "второй раз — тишина"


def test_a_hand_changed_port_of_a_channel_managed_link_asks_to_put_it_back(
        services, make_active_client, monkeypatch, tmp_path, fake_routing):
    """Агент с документом конфигурации (cfg1): конфиг линка ведёт бот, файла
    перевыпуска нет, а новый порт шлюз не узнает — линк мёртв, канал тоже.
    Слот держит согласованный порт (его знают шлюз и документ — подхвати
    слот ручной, документ увёз бы его шлюзу как «правду»), файервол не
    трогается; уведомление Н8 просит вернуть прежний ListenPort, без кнопки
    перевыпуска. Один раз на ручной порт; другой ручной порт — снова Н8."""
    from awgbot.util import gwlink
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    services.db.gateway_add(pi.device_id, "awglink", 47231, "10.99.99.0/30", slot_id=1)
    services.gwlink_session_opened(1, "3.3.0", gwlink.PROTO, caps=("cfg1", "confirm1"))
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    refreshed = []
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: refreshed.append(1))
    (tmp_path / "awglink.conf").write_text("[Interface]\nAddress = 10.99.99.1/30\nListenPort = 443\n")
    notes = _port_said(services)
    assert services.db.gateway(1).link_port == 47231, "слот подхватил ручной порт агента с документом"
    assert refreshed == [], "файервол перерисован под ручной порт"
    assert len(notes) == 1
    # слова (ручной порт, согласованный, интерфейс; без совета перевыпуска) — у шаблона события
    assert notes[0].fields == {"slot": {"id": 1, "name": services._gw_display(services.db.gateway(1))},
                               "port": 443, "agreed": 47231, "iface": "awglink"}
    assert notes[0].actions == (), "под Н8 кнопка перевыпуска — она ничего не довезёт"
    assert _port_said(services) == [], "второй раз — тишина"
    (tmp_path / "awglink.conf").write_text("[Interface]\nAddress = 10.99.99.1/30\nListenPort = 8443\n")
    again = _port_said(services)
    assert [e.kind for e in again] == [ev.evt_gateway_link_port_changed_outside]
    assert (again[0].fields["port"], again[0].fields["agreed"]) == (8443, 47231)
    assert services.db.gateway(1).link_port == 47231 and refreshed == []


def test_putting_the_port_back_as_asked_does_not_ask_to_undo_it(
        services, make_active_client, monkeypatch, tmp_path, fake_routing):
    """Н8 просит вернуть прежний ListenPort. Человек вернул — линк ожил
    сам, слот так и стоял на прежнем порту. Новое Н8 «изменён руками
    на прежний — верни ListenPort = <ошибочный>» в этот момент толкало бы
    человека отменить собственное исправление и снова положить линк. Метка
    стёрта: тот же ручной порт ещё раз — снова Н8."""
    from awgbot.util import gwlink
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    services.db.gateway_add(pi.device_id, "awglink", 47231, "10.99.99.0/30", slot_id=1)
    services.gwlink_session_opened(1, "3.3.0", gwlink.PROTO, caps=("cfg1", "confirm1"))
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: None)
    (tmp_path / "awglink.conf").write_text("[Interface]\nAddress = 10.99.99.1/30\nListenPort = 443\n")
    _port_said(services)
    (tmp_path / "awglink.conf").write_text("[Interface]\nAddress = 10.99.99.1/30\nListenPort = 47231\n")
    back = _port_said(services)
    assert services.db.gateway(1).link_port == 47231, "слот не на прежнем порту"
    assert back == [], f"после возврата порта ушло: {[e.name for e in back]}"
    (tmp_path / "awglink.conf").write_text("[Interface]\nAddress = 10.99.99.1/30\nListenPort = 443\n")
    assert len(_port_said(services)) == 1, "метка ручного порта не стёрта после возврата"


def test_link_unit_is_refreshed_when_the_template_is_from_an_older_version(services, monkeypatch, tmp_path):
    """Шаблон юнита прежней версии останавливал линк абсолютным путём к
    awg-quick и не применял смену порта: бот на старте зовёт реассерт и при
    старом юните, и при устаревшем шаблоне; при свежем — молчит."""
    runs = []
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: runs.append(mode))
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    legacy = tmp_path / "awg-link.service"; tmpl = tmp_path / "awg-link@.service"
    monkeypatch.setattr(services, "_LEGACY_LINK_UNIT", str(legacy))
    monkeypatch.setattr(services, "_LINK_UNIT_TEMPLATE", str(tmpl))
    assert services.gateway_units_migrate() is False and runs == []
    tmpl.write_text("[Service]\nExecStop=/usr/bin/awg-quick down %i\n")
    assert services.gateway_units_migrate() is True and runs == ["--reassert"]
    tmpl.write_text("[Service]\nExecStop=/usr/local/sbin/routing-link-setup.sh --down\n")
    assert services.gateway_units_migrate() is False and runs == ["--reassert"]
    legacy.write_text("[Service]\n")
    assert services.gateway_units_migrate() is True and runs == ["--reassert", "--reassert"]


# ── байты канала линка — не улика живости ────────────────────────────────────
# Канал ВПС ↔ шлюз (снимки, диагностика, фиды) идёт тем же линком. Его байты
# считает слушатель (services.channel.account(слот, rx, tx) на сообщение); на
# счётчиках линка они же плюс накладные WireGuard: около 96 байт на сегмент в
# сторону данных и ACK той же длины навстречу.

_WG_SEGMENT = 96


def _channel_on_link(services, monkeypatch, *, rx: int = 0, tx: int = 0, msgs: int = 1):
    """Каждый такт канал слота 1 передаёт rx/tx полезной нагрузки за msgs
    сообщений: слушатель считает её, счётчики линка — её же с накладными."""
    real = routing.link_peer_state
    chan = {"rx": 0, "tx": 0}

    def link_peer_state(iface=""):
        st = real(iface)
        if st is None or iface != "awglink":
            return st
        services.channel.account(1, rx=rx, tx=tx)
        for _ in range(msgs - 1):
            services.channel.account(1)
        chan["rx"] += rx + msgs * _WG_SEGMENT
        chan["tx"] += tx + msgs * _WG_SEGMENT
        return {**st, "rx": st["rx"] + chan["rx"], "tx": st["tx"] + chan["tx"]}
    monkeypatch.setattr(routing.probes, "link_peer_state", link_peer_state)


def test_channel_replies_are_not_return_traffic_of_the_clients(two, services, fake_routing, monkeypatch):
    """Аплинк шлюза лёг: пользователи шлют в линк, обратно тихо. Человек открыл
    диагностику слота — шлюз отвечает таблицей и журналом тем же линком. Без
    вычета эти ответы сходили бы за обратный трафик пользователей: автомат считал
    бы путь живым и не переложил трафик на резерв ровно тогда, когда человек
    разбирается со сломанным слотом."""
    _settle(services)
    probes = _probe_log(services, monkeypatch)
    fake_routing.link_tx_step, fake_routing.link_rx_step = 1 << 20, 0   # спрос без ответа
    _channel_on_link(services, monkeypatch, rx=1 << 20, tx=256, msgs=12)
    services.probe[1] = "down"
    need = services._rt_fail_need()
    for _ in range(need):
        services.routing_liveness_tick()
    assert probes.count(1) == need, "ответы канала приняты за улику — зонд не пошёл"
    assert services.active_gateway().id == 2, "отказ активного не замечен из-за байтов канала"


def test_feeds_sent_over_the_channel_are_not_client_demand(two, services, fake_routing, monkeypatch):
    """ВПС везёт шлюзу фиды — сотни килобайт в линк. Приняв их за спрос
    пользователей без ответа, автомат зондировал бы наружу каждым тактом — коннект
    раз в полминуты с адреса ВПС в одну цель, та самая сигнатура простоя."""
    import random
    import time as _time
    clock = {"t": 10_000.0}
    monkeypatch.setattr(_time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(random, "uniform", lambda a, b: 1.0)
    _settle(services)
    fake_routing.link_rx_step = fake_routing.link_tx_step = 0            # пользователей нет
    _channel_on_link(services, monkeypatch, tx=300 * 1024, msgs=4)
    probes = _probe_log(services, monkeypatch)
    for _ in range(5):
        clock["t"] += 30
        services.routing_liveness_tick()
    assert probes.count(1) == 0, f"фиды по каналу вызвали {probes.count(1)} зондов наружу"
    assert services.active_gateway().id == 1


def test_slot_env_carries_the_endpoint_host_from_settings(services, monkeypatch):
    """network.server_host задан — скрипт линка получает ENDPOINT_HOST и не
    берёт первый глобальный адрес интерфейса (за 1:1 NAT он приватный)."""
    from types import SimpleNamespace
    from awgbot.common import config as _c
    from awgbot.common import settings as _st
    live = {}
    monkeypatch.setattr(_st, "get", lambda k, d=None: live.get(k, d))
    gw = SimpleNamespace(link_if="awglink", link_port=443, link_cidr="10.99.99.0/30")
    monkeypatch.setattr(_c, "SERVER_HOST", "vpn.example.org")
    assert services._slot_env(gw)["ENDPOINT_HOST"] == "vpn.example.org"
    live["app.network.server_host"] = "new.example.org"              # «✏️ Домен» без рестарта
    assert services._slot_env(gw)["ENDPOINT_HOST"] == "new.example.org", "файл шлюза нёс хост на момент старта"
    live.clear()
    monkeypatch.setattr(_c, "SERVER_HOST", "")
    assert "ENDPOINT_HOST" not in services._slot_env(gw)
    monkeypatch.setattr(_c, "SERVER_HOST", "bad host;rm")
    assert "ENDPOINT_HOST" not in services._slot_env(gw), "мусор из настроек ушёл в окружение скрипта"


def test_removing_a_slot_forgets_its_bot_token_and_the_ping_memory(two, services, monkeypatch, tmp_path):
    """Токен снятого устройства уезжал в файл первого применения нового слота с
    тем же номером — два агента на одном токене; и память отказа пинга — тоже."""
    env = tmp_path / "env"
    env.write_text("BOT_TOKEN=DUMMY\nGW_BOT_TOKEN=111:AAA\nGW_BOT_TOKEN_2=222:BBB\n", encoding="utf-8")
    monkeypatch.setenv("AWG_BOT_ENV", str(env))
    assert services.gw_bot_token(2) == "222:BBB"
    services.agent.mark.remove_slot(2)
    assert services.gw_bot_token(2) == "" and services.gw_bot_token(1) == "111:AAA"
    assert "GW_BOT_TOKEN_2" not in env.read_text(encoding="utf-8")


def test_a_failed_ping_is_remembered_and_the_card_does_not_ping_again_at_once(two, services, monkeypatch):
    """При лежащем шлюзе каждое открытие карточки стоило ip addr и ping -c 3 —
    секунды спиннера; отказ помнится пять минут."""
    from awgbot.infra import routing as rt
    calls = []
    monkeypatch.setattr(rt.probes, "ping_peer", lambda iface="": calls.append(iface) or None)
    st = services.gateway_screen_state(2, lazy_ping=True)
    assert st["ping_ms"] is None and calls == ["awglink2"]
    st = services.gateway_screen_state(2, lazy_ping=True)
    assert st["ping_ms"] is None and calls == ["awglink2"], "карточка снова ждала ping -c 3"
    monkeypatch.setattr(rt.probes, "ping_peer", lambda iface="": calls.append(iface) or 12)
    services._gw_ping_forget(2)                            # снятие/смена слота — память долой
    st = services.gateway_screen_state(2, lazy_ping=True)
    assert st["ping_ms"] == 12 and calls == ["awglink2", "awglink2"]


def test_cold_start_after_an_update_from_the_boot_time_key_is_warm(two, services, monkeypatch):
    """Ключ 3.1.0 — метка загрузки (`routing_host_boot_at`); новый — boot_id без
    переноса. Первый старт после обновления считался холодным, и при удержанном
    резерве трафик молча уходил на предпочтительный слот."""
    from awgbot.infra import bootid
    admin, g1, g2 = two
    services.db.set_state(services._RT_ACTIVE_KEY, "2")
    services.db.set_state("routing_host_boot_at", "1700000000")
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=None: "boot-a")
    assert services.routing_cold_start().id == 2 and services.switched == [], "обновление принято за ребут"
    assert services.db.get_state(services._RT_BOOT_KEY) == "boot-a"


def test_cold_start_puts_slot_policy_before_probing(two, services, monkeypatch):
    """После ребута правил слотов ещё нет (их ставит первый такт живости, а
    планировщик стартует позже): без политики зонд резерва шёл бы по основной
    таблице и отвечал «OK» за мёртвый линк. Холодный старт ставит её сам."""
    from awgbot.infra import bootid
    calls = []
    monkeypatch.setattr(services, "_ensure_gateway_policy", lambda: calls.append(1))
    services.db.set_state(services._RT_ACTIVE_KEY, "2")
    services.db.set_state(services._RT_BOOT_KEY, "boot-a")
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=None: "boot-a")
    services.routing_cold_start()
    assert calls == [], "тёплый старт обвязку не трогает"
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=None: "boot-b")
    services.routing_cold_start()
    assert calls == [1], "холодный старт: политика слотов до зондов"


def test_chat_edits_of_channel_data_request_delivery_at_once(two, services):
    """Подсети, режим без VPN (с ним — подсети соседей), адреса SSH уезжают
    шлюзам сразу, а не на следующей сверке через минуты: сервис дёргает
    channel_touch."""
    calls = []
    services.channel_touch = lambda: calls.append(1)
    services.agent.mark.set_lan_subnets(1, "192.168.50.0/24")
    services.agent.gwpeers.set_lan_mode(1, True)
    assert len(calls) == 2, "правка из чата не запросила доставку каналом"
