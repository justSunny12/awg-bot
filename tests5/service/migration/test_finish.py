"""Отмена и завершение переезда, перезапуск после завершения, «интерфейс стал основным» после перезапуска; порты,
которые модуль исполняет для нижних.

Цена ошибки: отмена оставляет двойников с живыми пирами второго интерфейса; не переехавшие устройства перестают
работать без предупреждения; интерфейс окна становится основным раньше, чем закрыты пары, — записи остаются
указывать на прежний; пара, не закрывшаяся из-за отказа службы хоста, теряется, а повтор трогает уже закрытые;
служба перезапускается без паузы кворума или не перезапускается вовсе, и новый интерфейс не действует; «интерфейс
стал основным» не приходит или приходит на каждом старте; замер живости по погашенному интерфейсу поднимает ложную
тревогу.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from tests5.kit import refused

from ._make import DNS, MAIN, NEXT, migration_serves


def _moving(w, n: int = 2):
    p = w.user(700, "Ann")
    devs = [w.dev(p, f"Dev{i}") for i in range(n)]
    w.started()
    return p, devs


def _admin(w, fn, *args):
    with w.admin_as():
        return fn(*args)


# ── отмена ───────────────────────────────────────────────────────────────────

def test_cancel_keeps_the_twins_alive_and_the_old_interface_main(w):
    """Отмена не роняет связь: двойники и их пиры остаются, людям видны старые записи; ответ — сколько уже
    переехало (двойники с рукопожатием)."""
    p, (d1, d2) = _moving(w)
    t1, t2 = w.twin(d1), w.twin(d2)
    w.traffic.online(t1)
    n = _admin(w, w.migration.cancel)
    assert n == 1, "ответ отмены — не число переехавших устройств"
    assert {t1, t2} <= {x.id for x in w.devices.all()}, "отмена сняла двойников"
    assert len(w.wires.peers[NEXT]) == 2, "отмена сняла пиры двойников со второго интерфейса"
    assert w.devices.get(d1).visible and not w.devices.get(t1).visible, "после отмены людям видна не старая запись"
    assert w.peers.api.calls_of("iface_promote") == [] and w.peers.main == MAIN
    assert len(w.resolver.calls_of("moving_cancel")) == 1
    assert w.migration.state().stage == "prepared"


def test_cancel_leaves_the_window_interface_up(w):
    _moving(w)
    _admin(w, w.migration.cancel)
    assert w.peers.api.calls_of("iface_retire") == [], "отмена погасила второй интерфейс"
    st = w.migration.state()
    assert (st.stage, st.interface, st.blocked) == ("prepared", NEXT, "prepared")


def test_a_moved_twin_after_cancel_is_an_orphan_with_its_peer(w):
    p, (d1, d2) = _moving(w)
    t1 = w.twin(d1)
    assert w.migration.orphans() == [], "пока переезд идёт, сирот нет"
    _admin(w, w.migration.cancel)
    w.traffic.online(t1)
    got = w.migration.orphans()
    assert [(o.device, o.profile, o.name) for o in got] == [(t1, "Ann", "Dev0")], "переживший отмену двойник не назван"
    key = next(x.public_key for x in w.devices.wire() if x.device == t1)
    assert key in w.wires.peers[NEXT], "пир сироты снят"


def test_a_start_after_cancel_reuses_the_live_twins(w):
    p, (d1, d2) = _moving(w)
    twins = {w.twin(d1), w.twin(d2)}
    _admin(w, w.migration.cancel)
    again = _admin(w, w.migration.start)
    assert (again.started, again.born, again.already) == (True, 0, 2), "повторное включение не взяло живых двойников"
    assert {w.twin(d1), w.twin(d2)} == twins and len(w.devices.all()) == 4, "повторное включение родило дубли"


def test_a_handover_code_returns_to_the_old_record_on_cancel(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.devices.handover(d)
    w.started()
    twin = w.twin(d)
    assert w.identity.code_live("holder", twin)
    _admin(w, w.migration.cancel)
    assert w.identity.code_live("holder", d), "код передачи после отмены не вернулся к старой записи"
    assert not w.identity.code_live("holder", twin)


# ── завершение ───────────────────────────────────────────────────────────────

def test_finish_names_who_stops_working_before_the_press(w):
    p, (d1, d2) = _moving(w)
    w.traffic.online(w.twin(d1))
    w.counters()
    w.sched("migration").run_woken()
    fp = w.migration.finish_preview()
    assert fp.pairs == 2 and [(n.profile, n.device) for n in fp.dropped] == [("Ann", "Dev1")]


def test_finish_before_the_start_is_not_running(w):
    e = refused(_admin, w, w.migration.finish)
    assert (e.name, e.data["why"]) == ("failed", "not_running")


def test_finish_closes_the_pairs_then_promotes_and_schedules_the_restart(w):
    p, (d1, d2) = _moving(w)
    t1, t2 = w.twin(d1), w.twin(d2)
    at_promote: list[int] = []

    def promote(iface: str) -> None:
        at_promote.append(len(w.devices.all()))
        w.peers._promote(iface)
    w.peers.api.reset("iface_promote").answer_with("iface_promote", promote)
    got = _admin(w, w.migration.finish)
    assert at_promote == [2], "интерфейс окна стал основным раньше, чем закрыты пары"
    assert (got.pairs, got.failed, got.promoted) == (2, [], NEXT)
    assert {x.id for x in w.devices.all()} == {t1, t2}, "после финала остались старые записи"
    assert all(w.devices.get(t).twin_of is None for t in (t1, t2))
    now = w.clock.now()
    assert datetime.fromisoformat(got.restart_at) == now + timedelta(seconds=60)
    assert ("after", "migration.restart", 60, 0) in w.sched("migration").requests, "перезапуск не назначен"
    st = w.migration.state()
    assert (st.restart, datetime.fromisoformat(st.restart_at)) == (NEXT, now + timedelta(seconds=60))
    assert w.resolver.calls_of("moving_promote") == [{"old": MAIN}]
    assert "unit.restart" not in w.host.ops(), "служба перезапущена сразу, без минуты"


def test_a_pair_not_closed_by_a_host_refusal_is_retried_and_the_closed_are_not_touched(w):
    p, (d1, d2) = _moving(w)
    err = w.wires.refuse("drop")                        # первый снимаемый пир не снялся, следующие снимаются
    w.wires.port.reset("drop").raises("drop", err).answer_with("drop", w.wires._drop)
    first = _admin(w, w.migration.finish)
    assert (first.pairs, len(first.failed), first.promoted) == (1, 1, ""), \
        "незакрытая пара потеряна или интерфейс повышен до закрытия всех пар"
    closed = {x.id for x in w.devices.all() if x.pair is None}
    left = w.devices.all()
    again = _admin(w, w.migration.finish)
    assert (again.pairs, again.failed, again.promoted) == (1, [], NEXT)
    assert closed <= {x.id for x in w.devices.all()}, "повтор тронул уже закрытую пару"
    assert len(w.devices.all()) == 2 and len(left) == 3


def test_the_slot_device_follows_its_twin(w):
    p, (d1, _) = _moving(w)
    w.slots.reset("by_device").answer_with("by_device", lambda device: 3 if device == d1 else None)
    _admin(w, w.migration.finish)
    t1 = [x.id for x in w.devices.all() if x.name == "Dev0"][0]
    assert w.slots.calls_of("device_put") == [{"slot": 3, "device": t1}], "слот шлюза остался на старой записи"
    kept = w.slots.calls_of("keep_device_moved")
    assert len(kept) == 1 and kept[0]["slot"] == 3 and kept[0]["old_pub"] != kept[0]["new_pub"]


def test_a_slot_whose_pair_did_not_close_returns_to_the_old_record(w):
    """Как в 4.2.0: пир старой записи не снялся — пара остаётся нетронутой, слот шлюза — на старой записи (иначе
    отмена переезда оставила бы слот на спрятанном двойнике)."""
    p, (d1, _) = _moving(w)
    w.slots.reset("by_device").answer_with("by_device", lambda device: 3 if device == d1 else None)
    w.wires.refuse("drop")
    got = _admin(w, w.migration.finish)
    assert got.promoted == "" and got.failed, "стенд: отказ снятия пира не оставил пару"
    puts = [c["device"] for c in w.slots.calls_of("device_put")]
    assert puts and puts[-1] == d1, f"пара не закрыта, а слот остался на двойнике: {puts}"
    moved = w.slots.calls_of("keep_device_moved")
    assert len(moved) == 2 and (moved[0]["old_pub"], moved[0]["new_pub"]) == (moved[1]["new_pub"], moved[1]["old_pub"])


# ── перезапуск после завершения ──────────────────────────────────────────────

def test_the_restart_tick_restarts_the_agent(w):
    _moving(w)
    _admin(w, w.migration.finish)
    order: list[str] = []
    w.host.reset("unit.restart").answer_with("unit.restart", lambda name: order.append(name))
    w.tick("migration.restart")
    assert order == ["awg-agent.service"], "такт перезапуска не приказал перезапуск службе хоста"


def test_a_refused_restart_is_ordered_again_by_the_next_tick(w):
    _moving(w)
    _admin(w, w.migration.finish)
    w.host.reset("unit.restart").refuse("unit.restart", "failed", why="restart", detail="DUMMY")
    again = ("after", "migration.restart", 60, 0)
    ordered = w.sched("migration").requests.count(again)
    for _ in range(2):
        try:
            w.tick("migration.restart")
        except Exception:                                # отказ такта — строка журнала планировщика
            pass
    assert len(w.host.calls_of("unit.restart")) == 2, "непринятый приказ перезапуска не повторён"
    assert w.sched("migration").requests.count(again) == ordered + 2, "после отказа перезапуск не назначен снова"


def test_after_the_restart_the_promoted_interface_is_told_once(w):
    _moving(w)
    _admin(w, w.migration.finish)
    w.rebuild()
    w.start("migration")
    told = w.mig_events.of("evt_migration_promoted")
    assert [(e.fields["interface"], e.fields.get("dns")) for e in told] == [(NEXT, DNS)]
    assert "host.awg_prune" not in w.host.ops(), "сборки ядра убраны без смены поколения (в 4.2.0 — только при ней)"
    assert w.migration.state().restart == "", "ожидание перезапуска не снято"
    w.rebuild()
    w.start("migration")
    assert w.mig_events.of("evt_migration_promoted") == [], "«интерфейс стал основным» сказано второй раз"


def test_an_old_interface_that_did_not_go_down_is_retired_again(w):
    """Прежний основной не погас на старте (служба хоста разово отказала) — он не остаётся окном следующего
    переезда навсегда: гашение повторяют следующий старт и такт наблюдения, слово о повышении — один раз."""
    _moving(w)
    _admin(w, w.migration.finish)
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy",
                                                                             "why": "job"})
    w.rebuild()
    w.start("migration")
    assert len(w.mig_events.of("evt_migration_promoted")) == 1
    assert w.migration.state().stage != "off", "стенд: отказ гашения не оставил окна"
    w.peers.api.reset("iface_retire").answer_with("iface_retire", w.peers._retire)   # служба хоста снова гасит
    w.rebuild()
    w.start("migration")
    assert w.migration.state().stage == "off", "прежний основной остался окном переезда после отказа гашения"
    assert w.mig_events.of("evt_migration_promoted") == [], "«интерфейс стал основным» сказано второй раз"


def test_the_watch_tick_retires_the_old_interface_without_a_restart(w):
    _moving(w)
    _admin(w, w.migration.finish)
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy",
                                                                             "why": "job"})
    w.rebuild()
    w.start("migration")
    w.peers.api.reset("iface_retire").answer_with("iface_retire", w.peers._retire)
    w.tick("migration.watch")
    assert w.migration.state().stage == "off", "такт наблюдения не повторил гашение прежнего интерфейса"


# ── порты нижних ─────────────────────────────────────────────────────────────

def test_the_window_port_tells_a_pending_restart(w):
    port = migration_serves("Window", w.migration)
    assert port.restart_pending() is False
    _moving(w)
    assert port.restart_pending() is False
    _admin(w, w.migration.finish)
    assert port.restart_pending() is True, "замер живости по погашенному интерфейсу — ложная тревога"
    assert w.reloc.state().restart_pending is True


def test_the_relocation_port_opens_the_window_only_while_running(w):
    port = migration_serves("Relocation", w.migration)
    assert port.state().open is False
    w.prepared()
    assert port.state().open is False
    with w.admin_as():
        w.migration.start()
    assert port.state().open is True
    d = w.dev(w.user(701))
    pair = w.devices.pair(d)
    assert len(pair) == 2
    origin = next(x.id for x in pair if x.twin_of is None)   # в окне `devices.add` отвечает видимой записью — двойником
    assert port.twin(origin) == w.twin(origin), "второй вызов родил второго двойника"
    assert len(w.devices.all()) == 2


def test_the_generation_port_names_the_install_protocol_outside_a_migration(w):
    port = migration_serves("Generation", w.migration)
    assert port.protocol_id(MAIN) is None
