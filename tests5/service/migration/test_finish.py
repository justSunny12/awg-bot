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

def test_cancel_drops_the_twins_and_keeps_the_old_interface_main(w):
    p, (d1, d2) = _moving(w)
    twins = {w.twin(d1), w.twin(d2)}
    n = _admin(w, w.migration.cancel)
    assert n == 2
    assert [x.id for x in w.devices.pair(d1)] == [d1] and [x.id for x in w.devices.pair(d2)] == [d2]
    assert not twins & {x.id for x in w.devices.all()}, "двойник пережил отмену"
    assert w.wires.peers[NEXT] == {}, "пир двойника остался на втором интерфейсе"
    assert w.peers.api.calls_of("iface_promote") == [] and w.peers.main == MAIN
    assert len(w.resolver.calls_of("moving_cancel")) == 1
    assert w.migration.state().stage != "running"


def test_cancel_takes_the_window_interface_down(w):
    _moving(w)
    _admin(w, w.migration.cancel)
    assert w.peers.api.calls_of("iface_retire") == [{"iface": NEXT}], "интерфейс окна остался после отмены"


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


# ── перезапуск после завершения ──────────────────────────────────────────────

def test_the_restart_tick_pauses_the_pair_then_restarts_the_agent(w):
    _moving(w)
    _admin(w, w.migration.finish)
    order: list[str] = []
    w.restarts.reset("ahead").answer_with("ahead", lambda: order.append("pause"))
    w.host.reset("unit.restart").answer_with("unit.restart", lambda name: order.append(name))
    w.tick("migration.restart")
    assert order == ["pause", "awg-agent.service"], "перезапуск без паузы кворума"


def test_a_refused_restart_lifts_the_pause(w):
    _moving(w)
    _admin(w, w.migration.finish)
    w.host.reset("unit.restart").refuse("unit.restart", "failed", why="restart", detail="DUMMY")
    try:
        w.tick("migration.restart")
    except Exception:                                    # отказ такта — строка журнала планировщика
        pass
    assert len(w.restarts.calls_of("cancelled")) == 1, "приказ не принят, а пауза кворума осталась"


def test_after_the_restart_the_promoted_interface_is_told_once(w):
    _moving(w)
    _admin(w, w.migration.finish)
    w.rebuild()
    w.start("migration")
    told = w.mig_events.of("evt_migration_promoted")
    assert [(e.fields["interface"], e.fields.get("dns")) for e in told] == [(NEXT, DNS)]
    assert "host.awg_prune" in w.host.ops(), "сборки ядра прежнего поколения не убраны"
    assert w.migration.state().restart == "", "ожидание перезапуска не снято"
    w.rebuild()
    w.start("migration")
    assert w.mig_events.of("evt_migration_promoted") == [], "«интерфейс стал основным» сказано второй раз"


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
    assert len(w.devices.pair(d)) == 2
    assert port.twin(d) == w.twin(d), "второй вызов родил второго двойника"


def test_the_generation_port_names_the_install_protocol_outside_a_migration(w):
    port = migration_serves("Generation", w.migration)
    assert port.protocol_id(MAIN) is None
