"""Снятие устройства с `notify` — кому и какими словами говорит модуль устройств, решает актор вызова.

- держатель снял переданное ему устройство — владельцу «удалил у себя» с именем держателя, каким его
  звали до снятия, и местами владельца после снятия; самому держателю — ничего (итог он видит);
- владелец снял переданное устройство — держателю «удалил владелец» с именем владельца;
- администратор (и вызов без актора — свой процесс) — держателю «удалено администратором»;
- пользователь с собственным профилем, державший чужое, снимает его как держатель;
- без `notify` не говорит никто, кто бы ни снимал; отказ снятия (пир не снялся) — тоже молчание.

Цена ошибки: владелец не узнаёт, что место освободилось, или держатель слышит «администратор», когда
удалил владелец; отказ, о котором сказано как о сделанном, — человек ищет устройство, которое есть.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.domain.services.agentwire import acting
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from tests import eventkit, eventto

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID


def _lent(services, make_active_client, owner_tg, holder_tg, **kw):
    owner = make_active_client(name="o", tg_id=owner_tg, **kw)
    dc = services.add_device(owner.id, "DUMMY-phone")
    assert services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg).ok
    eventkit.take(services)
    return owner, dc


def _removed(services, actor: str | None, device: int, notify: bool = True) -> list:
    def step():
        services.agent.devices.remove(device, notify=notify)
    if actor is None:
        return eventto.fresh(services, step)
    with acting(actor):
        return eventto.fresh(services, step)


def test_the_holder_removing_tells_the_owner_his_seats_after_and_the_holders_name_as_read_before(
        services, fake_awg, make_active_client):
    from awgbot.util.textfmt.base import holder_name
    owner, dc = _lent(services, make_active_client, 7951, 7952, device_limit=3)
    services.add_device(owner.id, "DUMMY-own")
    before = services.db.get_device(dc.device_id)
    [e] = _removed(services, "telegram:7952", dc.device_id)
    assert (e.name, e.role, eventto.accounts(services, e)) == (ev.name(ev.evt_device_removed, "by_holder"),
                                                                 "user", [7951])
    assert e.fields == {"device": {"id": dc.device_id, "name": "DUMMY-phone"},
                        "holder": {"id": before.holder_client_id, "name": holder_name(before)},
                        "used": 1, "limit": 3}
    assert services.db.get_device(dc.device_id) is None


def test_the_owner_removing_a_lent_device_tells_the_holder_by_the_owners_name(
        services, fake_awg, make_active_client):
    from awgbot.util.textfmt.base import owner_name
    owner, dc = _lent(services, make_active_client, 7953, 7954)
    before = services.db.get_device(dc.device_id)
    [e] = _removed(services, "telegram:7953", dc.device_id)
    assert (e.name, e.role, eventto.accounts(services, e)) == (ev.name(ev.evt_device_removed, "by_owner"),
                                                                 "holder", [7954])
    assert e.fields == {"device": {"id": dc.device_id, "name": "DUMMY-phone"},
                        "owner": {"id": owner.id, "name": owner_name(before)}}


@pytest.mark.parametrize("actor", [f"telegram:{ADMIN}", None], ids=["admin", "own-process"])
def test_the_admin_and_the_own_process_tell_the_holder_that_the_admin_removed_it(
        services, fake_awg, make_active_client, actor):
    services.ensure_admin_client()
    _owner, dc = _lent(services, make_active_client, 7955, 7956)
    [e] = _removed(services, actor, dc.device_id)
    assert (e.name, e.role, eventto.accounts(services, e)) == (ev.name(ev.evt_device_removed, "by_admin"),
                                                                 "holder", [7956])
    assert e.fields == {"device": {"id": dc.device_id, "name": "DUMMY-phone"}}


def test_a_user_holding_with_an_own_profile_removes_as_the_holder(services, fake_awg, make_active_client):
    owner = make_active_client(name="o", tg_id=7957, device_limit=2)
    holder = make_active_client(name="h", tg_id=7958, device_limit=2)
    services.add_device(holder.id, "DUMMY-mine")
    dc = services.add_device(owner.id, "DUMMY-lent")
    assert services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=7958).ok
    eventkit.take(services)
    [e] = _removed(services, "telegram:7958", dc.device_id)
    assert (e.variant, e.role, eventto.accounts(services, e)) == ("by_holder", "user", [7957])
    assert (e.fields["used"], e.fields["limit"]) == (0, 2)


def test_an_owner_removing_an_own_device_nobody_holds_says_nothing(services, fake_awg, make_active_client):
    owner = make_active_client(name="o", tg_id=7959)
    own = services.add_device(owner.id, "DUMMY-own")
    assert _removed(services, "telegram:7959", own.device_id) == []


@pytest.mark.parametrize("actor", ["telegram:7962", "telegram:7961", None], ids=["holder", "owner", "own-process"])
def test_without_notify_nobody_hears_whoever_removes(services, fake_awg, make_active_client, actor):
    _owner, dc = _lent(services, make_active_client, 7961, 7962)
    assert _removed(services, actor, dc.device_id, notify=False) == []
    assert services.db.get_device(dc.device_id) is None


def test_a_removal_the_host_refused_says_nothing_and_keeps_the_device(
        services, fake_awg, make_active_client, monkeypatch):
    from awgbot.agent.devices._ports import Refused
    _owner, dc = _lent(services, make_active_client, 7963, 7964)
    host = services.agent.devices._p.host

    def refuse(*_a, **_k):
        raise Refused("DUMMY-host-says-no")
    monkeypatch.setattr(host, "peer_remove", refuse)
    with acting("telegram:7964"):
        before = {e.seq for e in eventkit.queued(services)}
        with pytest.raises(ApiError) as err:
            services.agent.devices.remove(dc.device_id, notify=True)
    assert (err.value.name, err.value.data.get("why")) == ("failed", "core")
    assert [e for e in eventkit.queued(services) if e.seq not in before] == []
    assert services.db.get_device(dc.device_id) is not None
