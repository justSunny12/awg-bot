"""Завершение переезда: отметки до повышения, запись поколения до успеха, окно до перезапуска.

Цена ошибки: устройство рождается на уходящем интерфейсе в промежутке «переезд выключен — ждёт перезапуска» и не
работает ни секунды; отказ записи файла поколения после повышения навсегда оставляет хост «старого» поколения при
новом основном интерфейсе — «ядро ждёт переезда» зовёт переезжать на уже применённое ядро, такт поднимает лишнее
окно, новые устройства рождаются со старым идентификатором протокола; остановка посреди завершения даёт ложное
«интерфейс стал основным»; включение или подготовка до перезапуска ложатся на интерфейс, который процесс ещё считает
основным; такт наблюдения каждые 20 с читает базу ради хвоста, которого давно нет.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel import merging
from awgbot.core.host.model import AwgGen
from awgbot.proto import owners
from tests5.kit import refused

from ._make import DNS, MAIN, NEXT, migration_serves

PROTO = "DUMMY-PROTO-2"
AGAIN = ("after", "migration.restart", 60, 0)


def _admin(w, fn, *args):
    with w.admin_as():
        return fn(*args)


def _moving(w, n: int = 1):
    p = w.user(700, "Ann")
    devs = [w.dev(p, f"Dev{i}") for i in range(n)]
    w.started()
    return p, devs


def _add(w, profile):
    with w.as_(w.tg_of(profile)):
        return w.devices.add(profile, "New")


def _restarted(w):
    w.rebuild()
    w.start("migration")


def _put_refused(w, *, once: bool) -> None:
    w.host.reset("host.awg_gen_put").refuse("host.awg_gen_put", "unavailable", why="io")
    if once:
        w.host.answer_with("host.awg_gen_put", w.host._put)


def _put_back(w) -> None:
    w.host.reset("host.awg_gen_put").answer_with("host.awg_gen_put", w.host._put)


class _Stop(BaseException):
    """Остановка процесса посреди вызова: её не ловит ни один обработчик тела."""


def _defines(w) -> int:
    return len(w.peers.api.calls_of("iface_define"))


# ── намерение — до повышения ─────────────────────────────────────────────────

def test_the_marks_stand_when_the_promotion_is_called_and_new_devices_wait(make):
    w = make(supply=(2, PROTO))
    p, _ = _moving(w)
    seen: list[tuple] = []

    def promote(iface: str) -> None:
        e = refused(_add, w, p)
        seen.append((w.migration.state().restart, w.migration.generation().applied, e.name, e.data.get("why")))
        w.peers._promote(iface)
    w.peers.api.reset("iface_promote").answer_with("iface_promote", promote)
    got = _admin(w, w.migration.finish)
    assert got.promoted == NEXT
    assert seen == [(NEXT, 2, "failed", "restart_pending")], \
        "в миг повышения отметки ожидания и поколения не стояли или выдача устройств не держалась"


def test_a_refused_promotion_drops_both_marks(make):
    w = make(supply=(2, PROTO))
    p, _ = _moving(w)
    w.peers.api.reset("iface_promote").refuse("iface_promote", "failed", {"why": "no_iface"})
    got = _admin(w, w.migration.finish)
    assert (got.promoted, got.restart_at) == (None, None)
    assert w.migration.state().restart is None, "отказ повышения оставил ожидание перезапуска"
    g = w.migration.generation()
    assert (g.applied, g.pending) == (1, True), "отказ повышения оставил отметку недописанного поколения"
    assert w.reloc.state().restart_pending is False and _add(w, p), "выдача устройств держится без повышения"
    assert AGAIN not in w.sched("migration").requests


def test_a_foreign_failure_in_the_tail_is_a_log_line_and_the_finish_succeeds(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    w.resolver.reset("moving_promote").raises("moving_promote", RuntimeError("DUMMY"))
    got = _admin(w, w.migration.finish)
    assert (got.promoted, got.generation_next) == (NEXT, False), "сбой шага хвоста отдал отказ завершения"
    assert w.host.gen == {"applied": 2, "target": None}, "сбой DNS остановил запись поколения"
    assert w.migration.state().restart == NEXT and AGAIN in w.sched("migration").requests
    w.resolver.reset("moving_promote").answer("moving_promote", DNS)
    _restarted(w)
    told = w.mig_events.of("evt_migration_promoted")
    assert [e.fields["interface"] for e in told] == [NEXT], "после перезапуска «интерфейс стал основным» не сказано"


def test_a_foreign_failure_before_the_peers_commit_drops_the_marks(make):
    w = make(supply=(2, PROTO))
    p, _ = _moving(w)
    w.peers.api.reset("iface_promote").raises("iface_promote", RuntimeError("DUMMY"))
    with pytest.raises(RuntimeError):
        _admin(w, w.migration.finish)
    assert w.migration.state().restart is None and w.migration.generation().applied == 1, \
        "основным не стал, а отметки остались — выдача держится до перезапуска руками"
    assert AGAIN not in w.sched("migration").requests and _add(w, p)


def test_a_foreign_failure_after_the_peers_commit_schedules_the_restart(make):
    w = make(supply=(2, PROTO))
    _moving(w)

    def promote(iface: str) -> None:
        w.peers._promote(iface)
        raise RuntimeError("DUMMY")
    w.peers.api.reset("iface_promote").answer_with("iface_promote", promote)
    with pytest.raises(RuntimeError):
        _admin(w, w.migration.finish)
    assert w.migration.state().restart == NEXT and w.migration.generation().applied == 2
    assert AGAIN in w.sched("migration").requests, "основным стал, а перезапуск не назначен"


# ── файл поколения не прочитан на завершении ─────────────────────────────────

def test_an_unread_generation_file_does_not_promote_and_a_new_round_does(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    w.host.reset("host.awg_gen").refuse("host.awg_gen", "unavailable", why="io")
    got = _admin(w, w.migration.finish)
    assert (got.failed, got.promoted) == ([], None)
    assert w.peers.api.calls_of("iface_promote") == [], "основной сменён при непрочитанном файле поколения"
    st = w.migration.state()
    assert (st.stage, st.window, st.restart) == ("prepared", NEXT, None)
    w.host.reset("host.awg_gen").answer_with("host.awg_gen", lambda: AwgGen(
        applied=w.host.gen["applied"], target=w.host.gen["target"], module_built=""))
    assert _admin(w, w.migration.start).started is True
    done = _admin(w, w.migration.finish)
    assert done.promoted == NEXT and w.peers.main == NEXT
    assert w.host.gen == {"applied": 2, "target": None}


# ── запись поколения — до успеха ─────────────────────────────────────────────

def test_a_generation_write_refused_once_is_completed_by_the_start(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    _put_refused(w, once=True)
    got = _admin(w, w.migration.finish)
    assert (got.promoted, got.generation_next) == (NEXT, False), "следующий переезд назван по устаревшему файлу"
    assert w.host.gen == {"applied": 1, "target": 2} and w.configs.calls_of("protocol_put") == []
    g = w.migration.generation()
    assert (g.applied, g.pending) == (2, False), "недописанное поколение — снова «ядро ждёт переезда»"
    assert "host.awg_prune" not in w.host.ops(), "сборки ядра убраны до записи поколения"
    defined = _defines(w)
    _restarted(w)
    assert w.host.gen == {"applied": 2, "target": None}, "поколение не дописано после перезапуска"
    assert w.configs.calls_of("protocol_put") == [{"value": PROTO}]
    w.tick("migration.prepare")
    assert w.mig_events.of("evt_migration_needed") == []
    assert _defines(w) == defined, "такт подготовки поднял окно на уже применённое поколение"
    assert w.host.ops().count("host.awg_prune") == 1


def test_until_the_generation_is_written_the_main_interface_counts_as_new(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    _put_refused(w, once=False)
    _admin(w, w.migration.finish)
    _restarted(w)
    port = migration_serves("Generation", w.migration)
    assert port.protocol_id(NEXT) == PROTO, "новые устройства основного рождаются со старым идентификатором"
    assert port.protocol_id(MAIN) is None
    g = w.migration.generation()
    assert (g.applied, g.pending) == (2, False)
    defined = _defines(w)
    w.tick("migration.prepare")
    assert w.mig_events.of("evt_migration_needed") == [] and _defines(w) == defined
    e = refused(_admin, w, w.migration.prepare, None, "")
    assert e.name == "unavailable" and _defines(w) == defined, "подготовка не дописала поколение первым делом"
    _put_back(w)
    w.tick("migration.watch")
    assert w.host.gen == {"applied": 2, "target": None}, "такт наблюдения не дописал поколение"
    assert w.configs.calls_of("protocol_put") == [{"value": PROTO}]
    assert w.host.ops().count("host.awg_prune") == 1, "уборка сборок — не один раз после успеха"
    assert port.protocol_id(NEXT) is None, "после доводки основной — на настройке установки"
    w.tick("migration.watch")
    assert w.host.ops().count("host.awg_prune") == 1


def test_the_due_generation_is_a_fact_of_this_host():
    assert merging.rule(owners.load(), "st_migration", "migration_generation_due") == ("current", None)


# ── до перезапуска ───────────────────────────────────────────────────────────

def test_between_the_finish_and_the_restart_prepare_and_start_wait(make):
    w = make(supply=(2, PROTO))
    w.prepared()
    _restarted(w)                       # окно поднял прежний процесс: свежий подъём этой жизни такт ещё не делал
    w.lock.write_text(f"AWG_GENERATION=3\nAWG_PROTOCOL_ID={PROTO}\n")   # поставка новее нового основного
    w.dev(w.user(700, "Ann"))
    _admin(w, w.migration.start)
    assert _admin(w, w.migration.finish).generation_next is True
    w.mig_events.clear()
    assert w.migration.state().restart == NEXT and w.migration.generation().pending is True
    defined = _defines(w)
    for fn, args in ((w.migration.prepare, (None, "")), (w.migration.start, ())):
        e = refused(_admin, w, fn, *args)
        assert (e.name, e.data.get("why")) == ("busy", "restart"), f"{fn.__name__} до перезапуска: {e}"
    assert w.tick("migration.prepare") is None
    assert _defines(w) == defined and w.mig_events.of("evt_migration_needed") == [], \
        "такт подготовки до перезапуска завёл окно от прежнего основного"


# ── остановка посреди завершения ─────────────────────────────────────────────

def test_a_start_with_the_marks_but_no_promotion_drops_them_silently(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    w.peers.api.reset("iface_promote").raises("iface_promote", _Stop())     # процесс остановлен посреди
    with pytest.raises(_Stop):
        _admin(w, w.migration.finish)
    assert w.migration.state().restart == NEXT and w.peers.main == MAIN
    w.peers.api.reset("iface_promote").answer_with("iface_promote", w.peers._promote)
    _restarted(w)
    assert w.mig_events.of("evt_migration_promoted") == [], "«интерфейс стал основным» о неповышенном"
    st = w.migration.state()
    assert (st.stage, st.window, st.restart) == ("prepared", NEXT, None)
    assert w.migration.generation().applied == 1, "отметка поколения пережила неповышенный интерфейс"
    assert w.host.gen == {"applied": 1, "target": 2}
    assert _admin(w, w.migration.start).started is True
    assert _admin(w, w.migration.finish).promoted == NEXT


# ── такт в покое ─────────────────────────────────────────────────────────────

def test_the_idle_watch_tick_reads_nothing_for_the_tail(make, monkeypatch):
    w = make(supply=(2, PROTO))
    _moving(w)
    _admin(w, w.migration.finish)
    _restarted(w)
    assert w.peers.old == [] and w.host.gen == {"applied": 2, "target": None}
    store = w.migration._c.store
    reads: list[str] = []
    for name in ("restart", "gen_due"):
        real = getattr(store, name)
        monkeypatch.setattr(store, name, lambda real=real, name=name: reads.append(name) or real())
    asked = len(w.peers.api.calls_of("ifaces"))
    w.tick("migration.watch")
    w.tick("migration.watch")
    assert reads == [], f"такт в покое читает базу ради хвоста: {reads}"
    assert len(w.peers.api.calls_of("ifaces")) == asked, "такт в покое спрашивает интерфейсы ради хвоста"


# ── шаги доводки независимы ─────────────────────────────────────────────────

def test_a_protocol_write_failing_on_disk_does_not_break_the_finish_or_the_old_retirement(make, monkeypatch):
    w = make(supply=(2, PROTO))
    _moving(w)
    w.configs.reset("protocol_put").raises("protocol_put", OSError("DUMMY"))
    got = _admin(w, w.migration.finish)
    assert got.promoted == NEXT, "отказ записи настройки отдал отказ завершения при состоявшемся повышении"
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy",
                                                                             "why": "job"})
    _restarted(w)
    assert len(w.peers.api.calls_of("iface_retire")) == 1, "отказ доводки поколения отменил гашение на старте"
    assert w.migration.generation().applied == 2
    _watch_independent(w, monkeypatch)


def test_a_foreign_failure_of_one_watch_step_does_not_stop_the_others(make, monkeypatch):
    w = make(supply=(2, PROTO))
    _moving(w)
    _put_refused(w, once=False)
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy",
                                                                             "why": "job"})
    _admin(w, w.migration.finish)
    _restarted(w)
    _put_back(w)
    w.configs.reset("protocol_put").raises("protocol_put", RuntimeError("DUMMY"))   # не отказ, а сбой
    _watch_independent(w, monkeypatch)


def _watch_independent(w, monkeypatch) -> None:
    """Такт наблюдения: доводка поколения отказывает, а гашение прежнего основного и само наблюдение идут."""
    store = w.migration._c.store
    looked: list[int] = []
    real = store.running
    monkeypatch.setattr(store, "running", lambda: looked.append(1) or real())
    retired = len(w.peers.api.calls_of("iface_retire"))
    w.tick("migration.watch")
    assert len(w.peers.api.calls_of("iface_retire")) == retired + 1, "отказ доводки поколения отменил гашение"
    assert looked, "отказ хвоста отменил наблюдение переезда"


def test_a_lasting_generation_refusal_is_warned_once_per_cause(make, caplog):
    w = make(supply=(2, PROTO))
    _moving(w)
    _put_refused(w, once=False)
    _admin(w, w.migration.finish)
    _restarted(w)
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="awgbot.agent.migration"):
        for _ in range(3):
            w.tick("migration.watch")
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING and "поколение" in r.getMessage()]
    assert warned == [], f"стойкий отказ записи поколения — предупреждение на каждый такт: {len(warned)}"
    assert len(w.host.calls_of("host.awg_gen_put")) >= 4, "такт перестал повторять доводку"


# ── сбой посреди шага старта и снятия отметок ────────────────────────────────

def test_a_start_step_failing_midway_leaves_the_tick_to_complete_the_generation(make):
    w = make(supply=(2, PROTO))
    _moving(w)
    _put_refused(w, once=False)
    _admin(w, w.migration.finish)
    w.rebuild()
    w.peers.api.reset("iface_names").raises("iface_names", RuntimeError("DUMMY")).answer_with(
        "iface_names", lambda: [i.name for i in w.peers._ifaces() if i.role != "old"])
    w.start("migration")
    _put_back(w)
    w.tick("migration.watch")
    assert w.host.gen == {"applied": 2, "target": None}, "сбой шага старта оставил такт без доводки поколения"
    assert w.configs.calls_of("protocol_put") == [{"value": PROTO}]
    assert w.migration.state().restart is None and w.peers.old == [], "такт не довёл исход и гашение"


def test_a_failed_drop_of_the_marks_schedules_the_restart(make, monkeypatch):
    w = make(supply=(2, PROTO))
    _moving(w)
    w.peers.api.reset("iface_promote").refuse("iface_promote", "failed", {"why": "no_iface"})
    store = w.migration._c.store
    real = store.restart_put

    def put(iface: str, at: str) -> None:
        if not iface:
            raise RuntimeError("DUMMY")
        real(iface, at)
    monkeypatch.setattr(store, "restart_put", put)
    with pytest.raises(RuntimeError):
        _admin(w, w.migration.finish)
    assert w.migration.state().restart == NEXT
    assert AGAIN in w.sched("migration").requests, "отметки не сняты, а перезапуск не назначен"


def test_a_failed_dns_read_on_the_start_does_not_hold_the_promotion_word(make):
    w = make(supply=(2, PROTO))
    p, _ = _moving(w)
    _admin(w, w.migration.finish)
    w.resolver.reset("users").raises("users", RuntimeError("DUMMY"))
    _restarted(w)
    assert [e.fields["interface"] for e in w.mig_events.of("evt_migration_promoted")] == [NEXT]
    assert w.migration.state().restart is None and _add(w, p), "сбой чтения DNS держит ожидание перезапуска"


def test_a_failed_promotion_word_is_repeated_once_by_the_tick(make, monkeypatch):
    w = make(supply=(2, PROTO))
    _moving(w)
    _admin(w, w.migration.finish)
    w.rebuild()
    events = w.migration._c.events
    real, failed = events.emit, []

    def emit(*args, **kw):
        if not failed:
            failed.append(1)
            raise RuntimeError("DUMMY")
        return real(*args, **kw)
    monkeypatch.setattr(events, "emit", emit)
    w.start("migration")
    assert w.mig_events.of("evt_migration_promoted") == [] and w.migration.state().restart == NEXT
    assert MAIN in w.peers.old, "прежний основной погашен при стоящем ожидании перезапуска"
    w.tick("migration.watch")
    w.tick("migration.watch")
    assert [e.fields["interface"] for e in w.mig_events.of("evt_migration_promoted")] == [NEXT], \
        "такт не повторил слово о повышении или сказал его дважды"
    assert w.migration.state().restart is None and w.peers.old == [], "отметка не снята или прежний не погашен"


def test_a_failed_names_read_on_the_start_is_decided_by_the_first_tick(make):
    w = make(supply=(2, PROTO))
    p, _ = _moving(w)
    _admin(w, w.migration.finish)
    w.rebuild()
    w.peers.api.reset("iface_names").raises("iface_names", RuntimeError("DUMMY")).answer_with(
        "iface_names", lambda: [i.name for i in w.peers._ifaces() if i.role != "old"])
    w.start("migration")
    assert w.mig_events.of("evt_migration_promoted") == [] and w.migration.state().restart == NEXT
    w.tick("migration.watch")
    w.tick("migration.watch")
    assert [e.fields["interface"] for e in w.mig_events.of("evt_migration_promoted")] == [NEXT], \
        "такт не разобрал исход завершения или сказал слово дважды"
    assert w.migration.state().restart is None and _add(w, p), "ожидание перезапуска держит выдачу устройств"
