"""События людей, устройств и хоста — через настоящую (строгую) очередь: кому, с какими полями,
сколько раз; прежний адресат уведомления и аккаунты, на которые событие доставит интерфейс
Telegram, совпадают.

Цена ошибки: после перевода места на очередь держатель или владелец не узнаёт о своём
устройстве (адресат не тот), событие не сходится с каталогом (в работе — запасная строка
администратору вместо слов человеку) или приходит дважды.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events as ev
from tests import eventkit, eventto

pytestmark = pytest.mark.integration


def _lent(services, make_active_client, owner_tg, holder_tg, name="DUMMY-phone"):
    owner = make_active_client(name="o", tg_id=owner_tg)
    dc = services.add_device(owner.id, name)
    services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg)
    return owner, dc


def test_the_holder_hears_that_the_owner_paused_and_the_owner_does_not(services, make_active_client):
    owner, dc = _lent(services, make_active_client, 7201, 7202)
    said = eventto.heard(services, lambda: services.enter_pause(owner.id, 3)[2])
    assert said == [(ev.evt_subscription_paused, 7202)], said
    [paused] = eventkit.queued(services, ev.evt_subscription_paused)
    assert paused.role == "holder" and paused.fields == {"profile": {"id": owner.id, "name": "o"},
                                                         "device": {"id": dc.device_id, "name": "DUMMY-phone"}}


def test_a_pause_with_nobody_holding_says_nothing(services, make_active_client):
    owner = make_active_client(name="o", tg_id=7203)
    services.add_device(owner.id, "DUMMY-own")
    assert eventto.heard(services, lambda: services.enter_pause(owner.id, 3)[2]) == []


def test_an_undelivered_greeting_waits_in_the_queue_and_is_not_issued_twice(services, mig, monkeypatch,
                                                                            make_active_client):
    """Канал не ответил — событие ждёт следующего такта интерфейса; второго поздравления по тому
    же устройству нет (рукопожатие засчитано один раз)."""
    from tests.integration._migration_common import _twin
    from awgbot.infra import awg as infra_awg
    from awgbot.util import timeutil
    c = make_active_client(name="c", tg_id=7204)
    dc = services.add_device(c.id, "DUMMY-note")
    services.migration_start()
    twin = _twin(services, dc.device_id)
    dev = services.db.get_device(twin.id)
    ts = int(timeutil.now().timestamp())
    monkeypatch.setattr(
        infra_awg, "show_dump", lambda iface=None: [{"public_key": dev.public_key, "rx": 1, "tx": 1,
                                                     "last_handshake": ts}] if iface == dev.iface else [])
    services.migration_watch()
    [hello] = eventkit.queued(services, ev.evt_migration_device_moved)
    assert eventkit.ack(services, hello, "failed_network")
    services.migration_watch()
    assert eventkit.queued(services, ev.evt_migration_device_moved) == [hello]
    assert eventkit.ack(services, hello) and eventkit.queued(services) == []
