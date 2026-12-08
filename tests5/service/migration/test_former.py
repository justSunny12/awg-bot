"""Прежний основной после завершения: не окно (двойники на нём не рождаются), гасится после перезапуска, записи,
оставшиеся на нём, уходят с ним; отмена — одной транзакцией без резолвера; планы — без службы хоста за окном.

Цена ошибки: второй переезд рождает двойников на уходящем интерфейсе; мёртвые записи карантина навсегда;
отмена роняет DNS двойников, с которыми живут люди.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.resolver.api import _ALL as RESOLVER_OPS
from awgbot.proto.errors import ApiError

from ._make import MAIN
from .test_finish import _admin, _moving


def _resolver_calls(w) -> int:
    return sum(len(w.resolver.calls_of(op)) for op in RESOLVER_OPS)


def _quarantined(w) -> int:
    key = base64.b64encode(b"\xab" * 32).decode()
    got = w.devices.quarantine(key, key, "192.0.2.77", MAIN)
    assert got is not None
    return int(got)


def _refuse_retire(w) -> None:
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy",
                                                                             "why": "job"})


def _start_refused_without_twins(w) -> None:
    n = len(w.devices.all())
    with pytest.raises(ApiError):
        _admin(w, w.migration.start)
    assert len(w.devices.all()) == n, "включение после завершения родило двойников"


def test_after_the_finish_there_is_no_window_and_start_refuses_before_the_restart(w):
    _moving(w)
    _admin(w, w.migration.finish)
    assert w.migration.state().window is None, "прежний основной числится окном переезда"
    _start_refused_without_twins(w)


def test_after_the_restart_with_a_refused_retire_start_still_refuses(w):
    _moving(w)
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    w.rebuild()
    w.start("migration")
    assert MAIN in w.peers.old and w.migration.state().window is None
    _start_refused_without_twins(w)


def test_a_record_left_on_the_former_main_goes_with_it_after_the_retire(w):
    _moving(w)
    q = _quarantined(w)
    assert w.migration.finish_plan().stay == [q], "план завершения не назвал запись, которая уйдёт с прежним"
    before = w.devices.unassigned_count()
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    w.rebuild()
    w.start("migration")
    assert q in {int(d.id) for d in w.devices.all()}, "запись снята до удачного гашения"
    w.peers.api.reset("iface_retire").answer_with("iface_retire", w.peers._retire)
    w.tick("migration.watch")
    assert q not in {int(d.id) for d in w.devices.all()}, "запись прежнего интерфейса пережила его гашение"
    assert w.devices.unassigned_count() == before - 1


def test_cancel_outside_a_migration_is_not_running(w):
    with pytest.raises(ApiError) as e:
        _admin(w, w.migration.cancel)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "not_running")


def test_cancel_does_not_call_the_resolver(w):
    _moving(w)
    n = _resolver_calls(w)
    _admin(w, w.migration.cancel)
    assert _resolver_calls(w) == n, "отмена позвала резолвер"
    assert w.migration.state().stage == "prepared"


def test_the_plans_take_the_window_by_name_without_reading_interfaces(w):
    _moving(w)
    n = len(w.peers.api.calls_of("ifaces"))
    w.migration.start_plan()
    w.migration.finish_plan()
    assert len(w.peers.api.calls_of("ifaces")) == n, "план читает интерфейсы у службы хоста"
