"""Ход переезда: кто переехал (первое рукопожатие двойника), «устройство переехало» один раз тому, у кого конфиг на
руках, готовность состава один раз; новое устройство в окне рождается парой; удалённое выпадает из состава.

Цена ошибки: «ваше устройство переехало» приходит на каждом такте или не тому человеку; администратору «все
переехали» приходит дважды или не приходит; такт наблюдения ждёт своего периода, хотя опрос только что записал
рукопожатие; новое устройство, заведённое в окне, получает конфиг старого интерфейса и после финала перестаёт
работать; удаление устройства посреди переезда отказывает или оставляет строку состава.
"""
from __future__ import annotations

from awgbot.agent.kernel.sched import Every
from tests5.people.users._make import ref

from ._make import NEXT


def _moving(w, n: int = 1, tg: int = 700):
    p = w.user(tg, "Ann")
    devs = [w.dev(p, f"Dev{i}") for i in range(n)]
    w.started()
    return p, devs


def _moved(w, *devices) -> None:
    for d in devices:
        w.traffic.online(w.twin(d))
    w.counters()
    w.sched("migration").run_woken()


def test_the_watch_tick_is_woken_by_the_counters_of_traffic(w):
    job = w.sched("migration").jobs["migration.watch"]
    assert job.wake == ("traffic",) and job.wake_counters is True and job.acts == "decision"
    assert w.sched("migration").when("migration.watch") == Every(20)
    assert job.jitter == 6, "сдвиг такта наблюдения — не 30 % периода"
    assert {d.key for d in job.rethink} == {"app.scheduler.migration_watch_seconds"}
    w.counters()
    assert "migration.watch" in w.sched("migration").woken()


def test_the_watch_period_follows_its_setting(make):
    w = make(settings={"app.scheduler.migration_watch_seconds": 45})
    assert w.sched("migration").when("migration.watch") == Every(45)


def test_a_first_handshake_of_the_twin_moves_the_device_and_tells_its_owner_once(w):
    p, (d,) = _moving(w)
    _moved(w, d)
    told = w.mig_events.of("evt_migration_device_moved")
    assert len(told) == 1, "«устройство переехало» сказано не один раз"
    assert told[0].fields["device"]["id"] in (int(d), int(w.twin(d)))
    assert [(t.role, t.participant) for t in told[0].to] == [("user", w.participant_of(p))], \
        "«переехало» сказано не тому, у кого конфиг"
    w.tick("migration.watch")
    assert len(w.mig_events.of("evt_migration_device_moved")) == 1
    assert w.migration.moved_devices() == [w.twin(d)], "переехавшие — номерами двойников (как в 4.2.0)"


def test_a_handed_device_is_told_to_its_holder(w):
    owner = w.user(700, "Ann")
    d = w.dev(owner)
    with w.as_(700):
        code = w.devices.handover(d).code
    holder = w.user(701, "Bob")
    with w.as_(701):
        w.identity.claim(code, "", "")
    w.started()
    _moved(w, d)
    told = w.mig_events.of("evt_migration_device_moved")
    assert [t.role for t in told[0].to] == ["holder"] and told[0].to[0].participant == w.participant_of(holder)


def test_a_handshake_of_the_old_record_is_not_a_move(w):
    p, (d,) = _moving(w)
    w.traffic.online(d)
    w.counters()
    w.sched("migration").run_woken()
    assert w.mig_events.of("evt_migration_device_moved") == [] and w.migration.moved_devices() == []


def test_the_ready_composition_is_told_once_per_migration(w):
    p, (d1, d2) = _moving(w, 2)
    _moved(w, d1)
    assert w.mig_events.of("evt_migration_ready") == []
    _moved(w, d2)
    ready = w.mig_events.of("evt_migration_ready")
    assert [(e.fields["devices_done"], e.fields["devices_total"], e.fields["profiles_done"],
             e.fields["profiles_total"]) for e in ready] == [(2, 2, 1, 1)]
    w.tick("migration.watch")
    w.rebuild()
    w.tick("migration.watch")
    assert w.mig_events.of("evt_migration_ready") == [], "«все переехали» сказано второй раз"
    assert w.migration.progress().complete is True


def test_progress_and_pending_by_names(w):
    p, (d1, d2) = _moving(w, 2)
    _moved(w, d1)
    assert [(n.profile, n.device) for n in w.migration.pending()] == [("Ann", "Dev1")]
    pp = w.migration.profile_progress(p)
    assert (pp.moved, pp.live, pp.visible) == (1, 2, 2)
    rows = {r.device: r.moved for r in w.migration.profile_devices(p)}
    assert rows == {d1: True, d2: False}
    ov = w.migration.overview()
    assert [(r.profile, r.moved, r.live) for r in ov.rows] == [(p, 1, 2)]


def test_a_device_removed_in_the_window_leaves_the_composition(w):
    p, (d1, d2) = _moving(w, 2)
    w.devices.remove(d2)
    assert w.migration.progress().devices_total == 1, "удалённое устройство осталось в составе"
    assert [n.device for n in w.migration.pending()] == ["Dev0"]
    _moved(w, d1)
    assert w.migration.progress().complete is True


def test_a_device_added_in_the_window_is_born_in_pair_through_the_relocation_port(w):
    p, _ = _moving(w)
    d = w.dev(p, "New")
    pair = w.devices.pair(d)
    assert len(pair) == 2 and {x.iface for x in pair} == {"awg0", NEXT}, \
        "новое устройство в окне получило конфиг только старого интерфейса"


def test_a_device_added_before_the_start_has_no_twin(w):
    p = w.user(700)
    w.prepared()
    d = w.dev(p)
    assert len(w.devices.pair(d)) == 1, "окно открыто до включения переезда"


def test_the_window_closes_after_a_cancel(w):
    p, _ = _moving(w)
    with w.admin_as():
        w.migration.cancel()
    d = w.dev(p, "After")
    assert len(w.devices.pair(d)) == 1


def test_the_admin_list_names_the_profile_of_the_moved(w):
    p, (d,) = _moving(w)
    _moved(w, d)
    told = w.mig_events.of("evt_migration_device_moved")[0]
    assert told.fields["device"] == ref(told.fields["device"]["id"], "Dev0")
