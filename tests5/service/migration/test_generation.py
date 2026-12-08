"""Поколение AmneziaWG как повод переезда, «ядро ждёт переезда», экран подготовки, повышение, которое не удалось.

Поколение поставки — манифест `install/awg.lock` (аргумент сборки `lock`), поколение основного интерфейса и цель
идущего переезда — файл хоста (`host.awg_gen`, `host.awg_gen_put`).

Цена ошибки: переезд, начатый при ядре нового поколения, не помечен целью и отменяется — двойники рождены под
поколение, которого основной интерфейс так и не получит; идентификатор протокола после финала остаётся прежним, и
новые устройства рождаются со ссылками старого поколения; сборки ядра убираются при переезде без смены поколения
(или не убираются при смене); «ядро ждёт переезда» молчит или зовёт поднять уже поднятый интерфейс; экран подготовки
предлагает занятый порт; повышение, которое не удалось, оставляет переезд в состоянии, из которого его не довести.
"""
from __future__ import annotations

import pytest

from tests5.kit import refused

from ._make import MAIN, NEXT, host_fake, migration_serves

PROTO = "DUMMY-PROTO-2"


def _admin(w, fn, *args):
    with w.admin_as():
        return fn(*args)


def _moving(w, n: int = 1):
    p = w.user(700, "Ann")
    devs = [w.dev(p, f"Dev{i}") for i in range(n)]
    w.started()
    return p, devs


# ── поколение поставки и цель переезда ───────────────────────────────────────

def test_the_generation_reads_the_supply_manifest(make):
    w = make(supply=(2, PROTO))
    g = w.migration.generation()
    assert (g.applied, g.target, g.pending) == (1, 2, True)


def test_without_a_manifest_the_supply_does_not_drive_the_generation(make):
    g = make(supply=None).migration.generation()
    assert (g.target, g.pending) == (0, False), "без манифеста поставка поколением не управляет"


def test_a_window_prepared_under_a_newer_supply_drives_the_migration_and_cannot_be_cancelled(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    assert w.host.calls_of("host.awg_gen_put") == [{"applied": 1, "target": 2}], "цель поколения не записана"
    assert w.migration.generation().aim == 2
    e = refused(_admin, w, w.migration.cancel)
    assert (e.data["why"], e.data["blocked"], e.data["generation"]) == ("blocked", "generation", 2)
    assert w.migration.generation().applied == 1


def test_a_start_under_the_same_generation_writes_no_target(make):
    w = make(supply=(1, PROTO))
    _moving(w)
    assert w.host.calls_of("host.awg_gen_put") == []
    assert w.migration.state().stage == "running"


def test_the_finish_of_a_generation_migration_lifts_the_generation_and_the_protocol(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    got = _admin(w, w.migration.finish)
    assert got.promoted == NEXT and got.generation_next is False
    assert w.host.gen == {"applied": 2, "target": None}, "поколение основного интерфейса не поднято до цели"
    assert w.configs.calls_of("protocol_put") == [{"value": PROTO}], "идентификатор протокола не поднят"
    assert w.host.ops().count("host.awg_prune") == 1, "сборки ядра прежнего поколения не убраны при смене поколения"


def test_a_still_newer_supply_waits_for_the_next_migration(make):
    w = make(supply=(2, PROTO))
    w.prepared()
    w.lock.write_text(f"AWG_GENERATION=3\nAWG_PROTOCOL_ID={PROTO}\n")
    p = w.user(700, "Ann")
    w.dev(p)
    with w.admin_as():
        w.migration.start()
    got = _admin(w, w.migration.finish)
    assert got.generation_next is True, "ядро ещё более нового поколения не названо"
    assert w.host.gen == {"applied": 2, "target": None}


def test_a_button_migration_leaves_the_kernel_builds_and_the_protocol(make):
    w = make(supply=(1, PROTO))
    _moving(w)
    _admin(w, w.migration.finish)
    w.rebuild()
    w.start("migration")
    assert "host.awg_prune" not in w.host.ops(), "сборки ядра убраны без смены поколения"
    assert w.configs.calls_of("protocol_put") == []


def test_the_generation_port_names_the_supply_protocol_for_the_window_only(make):
    w = make(supply=(2, PROTO))
    port = migration_serves("Generation", w.migration)
    w.prepared()
    assert port.protocol_id(NEXT) == PROTO and port.protocol_id(MAIN) is None


# ── цель поколения назначает подготовка ─────────────────────────────────────

def _define_sees(w) -> list[dict]:
    """Файл поколения в миг подъёма интерфейса окна."""
    seen: list[dict] = []

    def define(iface, subnet_prefix, port):
        seen.append(dict(w.host.gen))
        return w.peers._define(iface, subnet_prefix, port)
    w.peers.api.reset("iface_define").answer_with("iface_define", define)
    return seen


def test_the_prepare_aims_the_generation_before_the_interface_and_the_start_leaves_it(make):
    w = make(supply=(2, PROTO))
    seen = _define_sees(w)
    w.prepared()
    assert seen == [{"applied": 1, "target": 2}], "интерфейс окна поднят раньше, чем записана цель"
    assert w.migration.state().stage == "prepared"
    p = w.user(700, "Ann")
    w.dev(p)
    with w.admin_as():
        w.migration.start()
    assert w.host.calls_of("host.awg_gen_put") == [{"applied": 1, "target": 2}], "включение переписало цель"


def test_the_prepare_under_the_same_generation_writes_nothing(make):
    w = make(supply=(1, PROTO))
    w.prepared()
    assert w.host.calls_of("host.awg_gen_put") == []


def test_the_prepare_under_the_same_generation_drops_a_stale_target(make):
    w = make(supply=(1, PROTO), host=host_fake(applied=1, target=2))
    w.prepared()
    assert w.host.gen == {"applied": 1, "target": None}, "залежалая цель осталась окну без смены ядра"


def test_without_a_manifest_the_prepare_drops_a_stale_target(make):
    """Залежалая цель прежней подготовки иначе пережила бы новое окно, и включение отказывало бы по ней."""
    w = make(supply=None, host=host_fake(applied=1, target=2))
    w.prepared()
    assert w.host.gen == {"applied": 1, "target": None}


def test_an_unread_generation_refuses_the_prepare_and_defines_nothing(make):
    w = make(supply=(2, PROTO))
    w.host.reset("host.awg_gen").refuse("host.awg_gen", "failed", why="read")
    e = refused(_admin, w, w.migration.prepare, None, "")
    assert (e.name, e.data["op"]) == ("unavailable", "host.awg_gen"), "не прочитанное поколение — как первое"
    assert w.peers.api.calls_of("iface_define") == [] and "host.awg_gen_put" not in w.host.ops()


def _script_refused(f):
    f.refuse("iface_define", "failed", {"why": "script", "end": "failed", "ran_why": "exit", "detail": ""})


def _host_refused(f):
    from awgbot.agent.kernel.host import HostRefused
    from awgbot.proto.errors import HostRefusal
    f.raises("iface_define", HostRefused(HostRefusal(op="iface.define", code="failed", why="DUMMY", detail="",
                                                     path="")))


@pytest.mark.parametrize("fail", [_script_refused, _host_refused], ids=["script", "host"])
def test_a_refused_interface_leaves_the_target_written(make, fail):
    """Отказ подъёма цель не возвращает: цель без окна безвредна, а возврат при неузнанном исходе дал бы доводке
    окно без цели при ждущем поколении."""
    w = make(supply=(2, PROTO), host=host_fake(applied=1, target=3))
    fail(w.peers.api.reset("iface_define"))
    e = refused(_admin, w, w.migration.prepare, None, "")
    assert (e.name, e.data["why"]) == ("failed", "script")
    assert w.host.gen == {"applied": 1, "target": 2}
    assert w.host.calls_of("host.awg_gen_put") == [{"applied": 1, "target": 2}]


def test_a_window_prepared_before_an_update_is_not_retargeted(make):
    """Правило 4.2.0: окно, поднятое кнопкой при поставке 1, после обновления на поставку 2 остаётся переездом без
    смены ядра — интерфейс заведён скриптом прежней поставки; ядро нового поколения ждёт следующего переезда."""
    w = make(supply=(1, PROTO))
    assert w.prepared().interface == NEXT
    w.lock.write_text(f"AWG_GENERATION=2\nAWG_PROTOCOL_ID={PROTO}\n")
    assert w.host.gen == {"applied": 1, "target": None}
    assert w.migration.generation().aim is None, "окну без цели обещана смена ядра"
    p = w.user(700, "Ann")
    w.dev(p)
    with w.admin_as():
        w.migration.start()
    assert w.migration.state().stage == "running" and w.migration.generation().aim is None
    got = _admin(w, w.migration.finish)
    assert got.generation_next is True, "ядро нового поколения не названо ждущим"
    assert w.host.gen == {"applied": 1, "target": None}, "поколение поднято окну прежней поставки"
    assert w.configs.calls_of("protocol_put") == [] and "host.awg_prune" not in w.host.ops()
    w.rebuild()
    w.start("migration")
    assert w.mig_events.of("evt_migration_needed") == [], "шаг старта без окна говорит за такт"
    w.tick("migration.prepare")
    assert [e.variant for e in w.mig_events.of("evt_migration_needed")] == ["ready"]


def test_the_overview_of_a_button_window_under_a_newer_supply_names_no_generation(make):
    w = make(supply=(2, PROTO), host=host_fake(applied=1, target=None))
    w.peers._define(NEXT, "203.0.113", None)            # окно без цели — как поднятое кнопкой прежней поставкой
    with w.admin_as():
        w.migration.start()
    assert w.migration.generation().aim is None


# ── «ядро ждёт переезда» ─────────────────────────────────────────────────────

def test_the_start_step_without_a_window_leaves_the_word_to_the_tick(make):
    w = make(supply=(2, PROTO))
    w.events("migration").clear()
    w.start("migration")
    assert w.mig_events.of("evt_migration_needed") == []


def test_the_kernel_waits_for_a_start_once_the_interface_is_up(make):
    w = make(supply=(2, PROTO))
    w.prepared()
    w.events("migration").clear()
    w.start("migration")
    assert [e.variant for e in w.mig_events.of("evt_migration_needed")] == ["ready"]


def test_nothing_waits_while_the_migration_runs(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    w.events("migration").clear()
    w.start("migration")
    assert w.mig_events.of("evt_migration_needed") == [], "«ядро ждёт» при идущем переезде"


def test_nothing_waits_under_the_same_generation(make):
    same = make(supply=(1, PROTO))
    same.events("migration").clear()
    same.start("migration")
    assert same.mig_events.of("evt_migration_needed") == []


# ── экран подготовки ─────────────────────────────────────────────────────────

def test_the_prepare_screen_tells_a_busy_port(w):
    busy = w.migration.prepare_plan(51820)
    assert (busy.port, busy.port_free) == (51820, False), "порт основного интерфейса показан свободным"
    free = w.migration.prepare_plan(51999)
    assert (free.port, free.port_free) == (51999, True)
    main = next(i for i in w.peers.api.ifaces() if i.role == "main")
    assert (free.interface, main.name, main.port, main.subnet) == (NEXT, MAIN, 51820, "192.0.2.0/24")
    assert free.subnet_prefix and free.subnet_prefix != "192.0.2"
    rnd = w.migration.prepare_plan(None)
    assert (rnd.port, rnd.port_free) == (None, True), "порт не назван — его выберет служба хоста, числа на экране нет"
    assert w.peers.api.calls_of("iface_define") == [], "предпросмотр поднял интерфейс"


def test_a_port_another_program_listens_on_is_busy_and_is_not_taken(w):
    """Порт, который на хосте слушает другая программа (не AWG), занят: экран подготовки говорит это заранее,
    а подготовка его не берёт."""
    from awgbot.agent.sshaccess.model import Busy

    w.listeners.reset("port_busy").answer_with(
        "port_busy", lambda port: Busy(port=port, by="DUMMY") if port == 51999 else None)
    assert w.migration.prepare_plan(51999).port_free is False, "порт чужого слушателя показан свободным"
    assert w.migration.prepare_plan(52000).port_free is True
    got = refused(lambda: w.migration.prepare(51999, ""))
    assert (got.name, got.data.get("why")) == ("failed", "port")
    assert w.peers.api.calls_of("iface_define") == [], "подготовка пошла на занятый порт"


def test_an_unknown_listener_state_leaves_the_word_to_the_host(w):
    """Занятость порта слушателями не узнать — порт судится по конфигам AWG, последнее слово — за службой хоста."""
    from awgbot.proto.errors import ApiError

    w.listeners.reset("port_busy").raises("port_busy", ApiError("unavailable", {"via": "core", "op": "host.port_busy"}))
    assert w.migration.prepare_plan(51999).port_free is True


def test_a_busy_port_is_refused_by_prepare(w):
    e = refused(_admin, w, w.migration.prepare, 51820, "")
    assert (e.name, e.data["why"]) == ("failed", "port")
    e = refused(_admin, w, w.migration.prepare, 70000, "")
    assert e.data["why"] == "port"
    assert w.peers.api.calls_of("iface_define") == []


# ── повышение не удалось ─────────────────────────────────────────────────────

def test_a_refused_promotion_ends_the_migration_and_a_new_round_promotes(w):
    """Как в 4.2.0: пары закрыты — переезд выключен; интерфейс окна не стал основным и остаётся поднятым;
    следующие включение и завершение (пар больше нет) повышают его."""
    _moving(w, 2)
    w.peers.api.reset("iface_promote").refuse("iface_promote", "failed", {"why": "no_iface"})
    got = _admin(w, w.migration.finish)
    assert (got.pairs, got.failed, got.promoted, got.restart_at) == (2, [], None, None)
    st = w.migration.state()
    assert (st.stage, st.window, st.restart) == ("prepared", NEXT, None)
    assert ("after", "migration.restart", 60, 0) not in w.sched("migration").requests
    w.peers.api.reset("iface_promote").answer_with("iface_promote", w.peers._promote)
    again = _admin(w, w.migration.start)
    assert (again.started, again.born, again.already) == (True, 0, 0)
    done = _admin(w, w.migration.finish)
    assert (done.pairs, done.promoted) == (0, NEXT) and w.peers.main == NEXT


# ── «переехало» — по опросу трафика ──────────────────────────────────────────

def test_a_move_is_seen_by_the_traffic_poll_alone(w):
    """Рукопожатие двойника видно только опросу трафика (`traffic.handshakes`), а не живому чтению интерфейса окна:
    поздравление решается по всем записям пары, на каком бы интерфейсе двойник ни оказался."""
    p, (d,) = _moving(w)
    w.traffic.online(w.twin(d))
    w.counters()
    w.sched("migration").run_woken()
    assert len(w.mig_events.of("evt_migration_device_moved")) == 1
    assert w.peers.api.calls_of("show") == [], "поздравление спрашивало интерфейс окна, а не опрос трафика"
    asked = {int(x) for c in w.traffic.api.calls_of("handshakes") for x in c["devices"]}
    assert int(w.twin(d)) in asked


def test_the_aim_is_the_target_of_a_window_only(make):
    """Цель в файле без окна — не переезд; окно, заведённое под новое поколение, несёт цель и до включения, и во время;
    после завершения цели нет."""
    w = make(supply=(2, PROTO), host=host_fake(applied=1, target=2))
    assert w.migration.generation().aim is None, "залежалая цель без окна названа переездом сменой ядра"
    w.prepared()
    assert w.migration.generation().aim == 2, "до включения цель окна не видна"
    w.dev(w.user(700, "Ann"))
    with w.admin_as():
        w.migration.start()
    assert w.migration.generation().aim == 2
    _admin(w, w.migration.finish)
    assert w.migration.generation().aim is None
