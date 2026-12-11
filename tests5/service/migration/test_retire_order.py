"""Уборка прежнего основного по порядку: настройки основного → адрес резолвера его подсети → гашение → записи →
строка. Настройки не дописаны — прежний не трогается (серия, одно предупреждение); отказ записи настроек у резолвера
(`OSError`) — отказ шага в серии, а не исключение мимо неё; гашение после отказа снятия адреса идёт (как в 4.2.0).
Имя прежнего основного, пока стоит его строка, подготовка окна не берёт и после гашения.

Цена ошибки: погашенный интерфейс с адресом, который резолвер ещё слушает, не даёт резолверу подняться; прежний
гаснет, пока файл настроек называет его основным; отказ записи настроек резолвера повторяет предупреждение каждым
тактом; новое окно с именем прежнего перезаписывает его строку — адрес резолвера и записи прежнего не снимутся никогда.
"""
from __future__ import annotations

import base64
import logging


from ._make import DNS, MAIN
from .test_finish import _admin, _moving

LOG = "awgbot.agent.migration"


def _quarantined(w) -> int:
    key = base64.b64encode(b"\xab" * 32).decode()
    got = w.devices.quarantine(key, key, "192.0.2.77", MAIN)
    assert got is not None
    return int(got)


def _ids(w) -> set[int]:
    return {int(d.id) for d in w.devices.all()}


def _finished(w) -> int:
    _moving(w)
    q = _quarantined(w)
    _admin(w, w.migration.finish)
    return q


def _tracked(w, monkeypatch) -> list[str]:
    """Шаги уборки в порядке вызова — поверх ответов стенда."""
    seen: list[str] = []
    settle = w.peers.api.reset("main_settle")
    settle.answer_with("main_settle", lambda: seen.append("settings") or True)
    w.resolver.reset("moving_promote").answer_with("moving_promote", lambda old: seen.append("dns") or DNS)
    w.peers.api.reset("iface_retire").answer_with("iface_retire",
                                                  lambda iface: seen.append("retire") or w.peers._retire(iface))
    w.peers.api.reset("iface_drop").answer_with("iface_drop", lambda iface: seen.append("drop") or w.peers._drop(iface))
    real = w.devices.forget
    monkeypatch.setattr(w.devices, "forget", lambda device: seen.append("forget") or real(device))
    return seen


def _warnings(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == LOG and r.levelno >= logging.WARNING]


def test_the_former_main_is_cleaned_settings_first_then_dns_then_retire_then_records_and_row(w, monkeypatch):
    q = _finished(w)
    seen = _tracked(w, monkeypatch)
    w.rebuild()
    w.start("migration")
    assert seen == ["settings", "dns", "retire", "forget", "drop"], seen
    assert w.peers.old == [] and q not in _ids(w)


def test_the_promotion_word_names_the_former_main(w):
    _finished(w)
    w.rebuild()
    w.start("migration")
    told = w.mig_events.of("evt_migration_promoted")
    assert [e.fields.get("former") for e in told] == [MAIN], told


def test_settings_not_written_keep_the_former_main_up_with_one_warning_in_the_series(w, caplog):
    q = _finished(w)
    w.peers.api.reset("main_settle").answer("main_settle", False)
    dns = len(w.resolver.calls_of("moving_promote"))
    caplog.set_level(logging.DEBUG, logger=LOG)
    w.rebuild()
    w.start("migration")
    w.tick("migration.watch")
    assert w.peers.api.calls_of("iface_retire") == [], "прежний погашен при недописанных настройках"
    assert len(w.resolver.calls_of("moving_promote")) == dns, "адрес резолвера снят при недописанных настройках"
    assert MAIN in w.peers.old and q in _ids(w)
    assert len(_warnings(caplog)) == 1, [r.getMessage() for r in _warnings(caplog)]
    w.peers.api.reset("main_settle").answer("main_settle", True)
    w.tick("migration.watch")
    assert w.peers.old == [] and MAIN in w.peers.retired and q not in _ids(w)


def test_a_host_refusal_of_the_settings_keeps_the_former_main_up(w):
    _finished(w)
    w.peers.api.reset("main_settle").refuse("main_settle", "unavailable", {"via": "core", "code": "busy"})
    w.rebuild()
    w.start("migration")
    assert w.peers.api.calls_of("iface_retire") == [] and MAIN in w.peers.old


def test_a_write_failure_of_the_resolver_settings_is_a_step_refusal_in_the_series(w, caplog):
    def broken(old):
        raise OSError("DUMMY")
    q = _finished(w)
    w.resolver.reset("moving_promote").answer_with("moving_promote", broken)
    caplog.set_level(logging.DEBUG, logger=LOG)
    w.rebuild()
    w.start("migration")
    w.tick("migration.watch")
    assert MAIN in w.peers.retired, "отказ снятия адреса резолвера удержал гашение"
    assert MAIN in w.peers.old and q in _ids(w), "строка или запись сняты без снятия адреса резолвера"
    assert len(_warnings(caplog)) == 1, [r.getMessage() for r in _warnings(caplog)]
    w.resolver.reset("moving_promote").answer("moving_promote", DNS)
    w.tick("migration.watch")
    assert w.peers.old == [] and q not in _ids(w)


def test_a_window_does_not_take_the_name_of_a_retired_former_main_while_its_row_stands(w):
    w.peers.old.append("awg1")
    w.peers.retired.append("awg1")                         # погашен: каталог его не называет, строка стоит
    got = w.prepared()
    assert str(got.interface) == "awg2", got
    assert w.peers.old == ["awg1"]


def test_a_refused_retire_after_the_dns_keeps_the_records_and_the_row(w):
    q = _finished(w)
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy"})
    w.rebuild()
    w.start("migration")
    assert MAIN in w.peers.old and q in _ids(w)
