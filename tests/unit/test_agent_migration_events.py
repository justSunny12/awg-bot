"""Модуль переезда сам выпускает свои слова: «устройство переехало» — тому, у кого
конфиг на руках (держатель переданного устройства, иначе владелец), и доклад о
готовности когорты администратору — один раз за переезд, тем же шагом, что
отметка «доложено».

Цена ошибки: такт, вызванный мимо прежней обёртки (провод), заявляет хендшейк и
молчит — человек не узнаёт, что старый профиль можно удалить; поздравление
владельцу переданного устройства — просьба удалить конфиг, которого у него нет;
отметка «доложено» без доклада — администратор ждёт готовности, которая уже
наступила.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.kernel import tables
from awgbot.agent.kernel.events import EmitError, Events
from awgbot.agent.migration import _common
from awgbot.agent.migration.ops import Migration
from awgbot.proto import events as ev
from tests import eventkit
from tests.migrationstand import Stand

pytestmark = pytest.mark.unit

PIDS = {1: 41, 2: 42}                                    # профиль → участник


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "m.db")
    with s.kernel.tx(immediate=True):
        tables.ensure_services(s.kernel.conn())
    yield s
    s.close()


@pytest.fixture
def q(st) -> Events:
    return Events(st.kernel, clock=st.clock, strict=True)


@pytest.fixture
def mig(st, q) -> Migration:
    return Migration(st.kernel, clock=st.clock, events=q,
                     ports=dataclasses.replace(st.ports, participant=lambda p: PIDS.get(int(p or 0), 0)))


def test_the_tick_greets_the_owner_once(st, q, mig):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    twin = st.w.devices[mig._birth_twin(st.device(1, "a"))]
    st.w.dump = [{"public_key": twin.public_key, "last_handshake": 1_800_000_000}]
    assert len(mig._watch()) == 1 and mig._watch() == []
    assert eventkit.said(q) == [(ev.evt_migration_device_moved, "", "user", 41)]
    assert eventkit.queued(q)[0].fields == {"device": {"id": twin.id, "name": "a"}}


def test_a_lent_device_is_greeted_at_its_holder(st, q, mig):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    lent = st.w.devices[mig._birth_twin(st.device(1, "b"))]
    lent.friend_status, lent.friend_tg_id, lent.holder_client_id = "active", 555, 2
    assert mig._greet(lent) is not None
    assert eventkit.said(q) == [(ev.evt_migration_device_moved, "", "holder", 42)]


def test_nobody_to_greet_is_no_event(st, q, mig):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    own = st.w.devices[mig._birth_twin(st.device(1, "a"))]
    st.w.clients[1].tg_id = None
    assert mig._greet(own) is None
    st.w.clients[1].tg_id = 7001
    nobody = Migration(st.kernel, clock=st.clock, events=q, ports=st.ports)     # участника не назвали
    assert nobody._greet(own) is not None
    assert eventkit.queued(q) == [], "без аккаунта или участника — некому, как прежде"


def test_the_contract_greeting_only_answers(st, q, mig):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    twin = st.w.devices[mig._birth_twin(st.device(1, "a"))]
    assert mig.greeting(twin.id) is not None and eventkit.queued(q) == []


def test_readiness_is_one_event_with_the_counts(st, q, mig):
    a = st.device(1, "a")
    mig._start()
    st.twin_of(a.id).last_handshake = 1
    assert mig.ready() is not None and mig.ready() is None
    (note,) = eventkit.queued(q, ev.evt_migration_ready)
    assert note.fields == {"profiles_done": 1, "profiles_total": 1, "devices_done": 1, "devices_total": 1}


def test_readiness_that_cannot_be_queued_leaves_no_mark(st, q):
    a = st.device(1, "a")
    broken = Migration(st.kernel, clock=st.clock, ports=st.ports,
                       events=Events(st.kernel, clock=st.clock, strict=True, catalog={}))
    broken._start()
    st.twin_of(a.id).last_handshake = 1
    with pytest.raises(EmitError):
        broken.ready()
    assert st.key(_common.READY_ANNOUNCED) != "1"
