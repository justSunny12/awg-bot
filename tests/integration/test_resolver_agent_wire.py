"""Прежние имена резолвера пользователей поверх модуля агента: решение
администратора идёт через шов состояния и видно журналу пары, отметки такта
ему не видны; гостевой экземпляр модуля не собирает и отказывает прежним
отказом гостя.

Цена ошибки: решение, записанное мимо журнала пары, — второй сервер с
пользователями в отъезде решает по базе без него, и после возврата переезд
не переводит людей на свой резолвер; отметка такта как событие — журнал
растёт на строку каждые пять минут; гость, у которого модуль собран, — он
просит службу хоста резолвера, которым не управляет.
"""
from __future__ import annotations

import sqlite3
import types

import pytest

from awgbot.common import config, settings
from awgbot.domain.services import agentwire
from awgbot.domain.services.reserve.guest import GUEST_REFUSED
from awgbot.domain.services.types import ServiceError
from awgbot.infra import resolver
from awgbot.proto import events as ev
from awgbot.util import rsvjrn
from tests import eventkit, jrnequiv

pytestmark = pytest.mark.integration


def _capture(db) -> int:
    conn = db._connection()
    conn.execute("UPDATE jrn_meta SET capture = 1 WHERE id = 1")
    conn.commit()
    return int(conn.execute("SELECT COALESCE(MAX(i), 0) FROM jrn_events").fetchone()[0])


def _private(monkeypatch) -> None:
    real = settings.get
    over = {"app.client_config.dns1": "10.8.1.1", "app.client_config.dns2": "10.8.1.1"}
    monkeypatch.setattr(settings, "get", lambda k, d=None: over.get(k, real(k, d)))


def test_the_decision_through_the_former_name_is_an_event_of_the_pair_journal(services):
    after = _capture(services.db)
    services.set_private_dns_decision("pending")
    got = [(e.t, e.op, e.k) for e in jrnequiv.events_after(services.db._connection(), after)]
    assert got == [("server_state", "I", {"key": "private_dns_decision"})], got
    assert services.private_dns_decision() == "pending"


def test_the_follower_cannot_write_the_decision_through_the_module(services):
    services.db.jrn_pass(holder="peer", role="follower", why="тест: следование")
    with pytest.raises(sqlite3.IntegrityError) as e:
        services.set_private_dns_decision("dismissed")
    assert rsvjrn.is_refusal(e.value)
    assert services.private_dns_decision() == ""


def test_the_marks_of_the_tick_are_no_events(services, monkeypatch):
    _private(monkeypatch)
    monkeypatch.setattr(resolver, "probe", lambda a, **k: False)
    monkeypatch.setattr(resolver, "service_active", lambda: None)
    after = _capture(services.db)
    assert services.resolver_health_tick() == [] and eventkit.queued(services) == []
    assert services.resolver_health_tick() == []
    [note] = eventkit.queued(services)
    assert (note.kind, note.variant, note.urgency) == (ev.evt_dns_resolver_down, "no_answer", "critical")
    assert jrnequiv.events_after(services.db._connection(), after) == []


def test_the_guest_reads_the_resolver_state_as_before(services, monkeypatch):
    """Экран сервера у гостевого экземпляра читает состояние резолвера; от управления его
    закрывает перечень отказов гостя, а не отсутствие модуля."""
    monkeypatch.setattr(config, "GUEST", True)
    assert agentwire.build(services).resolver is not None
    assert services.private_dns_info()["mode"] in ("private", "public")


def test_without_the_module_reads_refuse_as_the_guest_and_exits_of_the_migration_do_nothing(services, monkeypatch):
    monkeypatch.setitem(services.__dict__, "agent", types.SimpleNamespace(resolver=None))
    monkeypatch.setattr(resolver, "run", lambda *a, **k: pytest.fail("служба хоста позвана без модуля"))
    for call in (services.private_dns_info, services.private_dns_offer_due, services.private_dns_for_migration,
                 services.resolver_health_tick, lambda: services.set_private_dns_decision("pending"),
                 lambda: services.private_dns_on_migration_start("10.9.1")):
        with pytest.raises(ServiceError, match=GUEST_REFUSED):
            call()
    assert services.private_dns_on_promote("10.8.1") == ""
    services.private_dns_on_cancel()
    services.resolver_ensure_dropin()
