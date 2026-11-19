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


def test_a_start_under_a_newer_supply_aims_the_generation_and_cannot_be_cancelled(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    assert w.host.calls_of("host.awg_gen_put") == [{"applied": 1, "target": 2}], "цель поколения не записана"
    st = w.migration.state()
    assert (st.blocked, st.generation) == ("generation", 2)
    e = refused(_admin, w, w.migration.cancel)
    assert (e.data["why"], e.data["blocked"], e.data["generation"]) == ("blocked", "generation", 2)
    ov = w.migration.overview()
    assert ov.generation is not None and (ov.generation.was, ov.generation.now) == ("1", "2")


def test_a_start_under_the_same_generation_writes_no_target(make):
    w = make(supply=(1, PROTO))
    _moving(w)
    assert w.host.calls_of("host.awg_gen_put") == []
    assert w.migration.state().blocked == "running"


def test_the_finish_of_a_generation_migration_lifts_the_generation_and_the_protocol(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    got = _admin(w, w.migration.finish)
    assert got.promoted == NEXT and got.generation_next is False
    assert w.host.gen == {"applied": 2, "target": None}, "поколение основного интерфейса не поднято до цели"
    assert w.configs.calls_of("protocol_put") == [{"value": PROTO}], "идентификатор протокола не поднят"
    assert w.host.ops().count("host.awg_prune") == 1, "сборки ядра прежнего поколения не убраны при смене поколения"


def test_a_still_newer_supply_waits_for_the_next_migration(make):
    w = make(supply=(3, PROTO), host=host_fake(applied=1, target=2))
    _moving(w)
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


# ── «ядро ждёт переезда» ─────────────────────────────────────────────────────

def test_the_kernel_waits_for_an_interface_first(make):
    w = make(supply=(2, PROTO))
    w.events("migration").clear()
    w.start("migration")
    got = w.mig_events.of("evt_migration_needed")
    assert [(e.variant, e.fields) for e in got] == [("interface_pending", {"generation": 2, "applied": 1})]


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
    busy = w.migration.prepare_preview(51820)
    assert (busy.port, busy.port_free) == (51820, False), "порт основного интерфейса показан свободным"
    free = w.migration.prepare_preview(51999)
    assert (free.port, free.port_free) == (51999, True)
    assert (free.interface, free.now_port, free.now_subnet_prefix) == (MAIN, 51820, "192.0.2")
    assert free.subnet_prefix and free.subnet_prefix != "192.0.2"
    rnd = w.migration.prepare_preview(None)
    assert (rnd.port, rnd.port_free) == (None, True), "порт не назван — его выберет служба хоста, числа на экране нет"
    assert w.peers.api.calls_of("iface_define") == [], "предпросмотр поднял интерфейс"


def test_a_port_another_program_listens_on_is_busy_and_is_not_taken(w):
    """Порт, который на хосте слушает другая программа (не AWG), занят: экран подготовки говорит это заранее,
    а подготовка его не берёт."""
    from awgbot.agent.sshaccess.model import Busy

    w.listeners.reset("port_busy").answer_with(
        "port_busy", lambda port: Busy(port=port, by="DUMMY") if port == 51999 else None)
    assert w.migration.prepare_preview(51999).port_free is False, "порт чужого слушателя показан свободным"
    assert w.migration.prepare_preview(52000).port_free is True
    got = refused(lambda: w.migration.prepare(51999, ""))
    assert (got.name, got.data.get("why")) == ("failed", "port")
    assert w.peers.api.calls_of("iface_define") == [], "подготовка пошла на занятый порт"


def test_an_unknown_listener_state_leaves_the_word_to_the_host(w):
    """Занятость порта слушателями не узнать — порт судится по конфигам AWG, последнее слово — за службой хоста."""
    from awgbot.proto.errors import ApiError

    w.listeners.reset("port_busy").raises("port_busy", ApiError("unavailable", {"via": "core", "op": "host.port_busy"}))
    assert w.migration.prepare_preview(51999).port_free is True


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
    assert (got.pairs, got.failed, got.promoted, got.restart_at) == (2, [], "", None)
    st = w.migration.state()
    assert (st.stage, st.interface, st.restart) == ("prepared", NEXT, "")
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
