"""Ожидание шлюзов после восстановления — события выпускает модуль копий сам:
вызванный по договору мимо прежних имён (как его позовёт провод) он говорит то же,
что прежние имена, и столько же раз.

Цена ошибки: такт канала или приём hello, переведённые на договор, снимают
ожидание молча — администратор не узнаёт, что шлюз вернулся или не вышел на
связь за срок; второе событие на тот же слот — шум.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.slots.model import SlotId
from awgbot.common import config
from awgbot.proto import events as ev
from awgbot.util import timeutil
from tests import eventkit

pytestmark = pytest.mark.integration


def _slot(services, make_active_client, slot: int = 2, name: str = "DUMMY-gw") -> dict:
    admin = make_active_client(name="DUMMY-admin", tg_id=int(config.ADMIN_ID), device_limit=0)
    dev = services.add_device(admin.id, name)
    services.db.gateway_add(dev.device_id, f"awglink{slot}", 8440 + slot, f"10.99.99.{(slot - 1) * 4}/30",
                            slot_id=slot)
    return {"empty": False, "slots": [{"slot": slot, "case": "same", "name": name, "label": "",
                                       "link_if": f"awglink{slot}"}]}


def test_hello_by_the_contract_is_one_event(services, make_active_client):
    services.restore_wait_start(_slot(services, make_active_client))
    assert eventkit.queued(services) == []
    got = services.agent.backups.restore_wait_hello(SlotId(2))
    assert [f.kind for f in got] == ["back"]
    (note,) = eventkit.queued(services)
    assert (note.kind, note.fields["slot"]["id"], note.fields["removed"]) == (ev.evt_backup_gateway_back, 2, False)
    assert services.agent.backups.restore_wait_hello(SlotId(2)) == [] and len(eventkit.queued(services)) == 1


def test_late_by_the_contract_is_one_event_per_slot(services, make_active_client):
    services.restore_wait_start(_slot(services, make_active_client))
    w = json.loads(services.db.get_state("restore_wait"))
    w["at"] = timeutil.to_iso(timeutil.shift(timeutil.now(), -16 * 60))
    services.db.set_state("restore_wait", json.dumps(w))
    got = services.agent.backups.restore_wait_tick()
    assert [f.kind for f in got] == ["not_back"]
    (note,) = eventkit.queued(services)
    assert (note.kind, note.variant) == (ev.evt_backup_gateway_not_back, "same_link")
    assert note.fields["iface"] == "awglink2" and note.fields["no_bot"] is services._wait_no_bot(2)
    assert services.agent.backups.restore_wait_tick() == [] and len(eventkit.queued(services)) == 1
