"""Модули людей говорят сами: операция агента, позванная напрямую (как её позовёт провод, без
прежней обёртки), выпускает те же события, что прежде выпускала обёртка, — тем же людям, с теми
же полями, по тем же условиям «не говорить». Строгая очередь сверяет поля с каталогом.

Цена ошибки: экран, переведённый на провод, зовёт операцию без обёртки — и человек не узнаёт
о продлении, блокировке, исчерпании или переносе устройства; либо узнаёт о том, о чём
администратор решил промолчать, либо слово приходит дважды.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.agent.enums import SubStatus
from awgbot.common import config
from awgbot.domain.services import BYTES_PER_GB as GB
from awgbot.domain.services.agentwire import acting
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil
from tests import eventkit, eventto

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID


def _lent(services, make_active_client, owner_tg, holder_tg, name="DUMMY-phone", **kw):
    owner = make_active_client(name="o", tg_id=owner_tg, **kw)
    dc = services.add_device(owner.id, name)
    services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg)
    return owner, dc


def _expired(services, client, kind="month"):
    now = timeutil.now()
    services.db.update_client_fields(client.id, period_start=timeutil.to_iso(now - datetime.timedelta(days=31)),
                                     period_end=timeutil.to_iso(now - datetime.timedelta(minutes=5)),
                                     period_kind=kind, status=SubStatus.ACTIVE)
    services.check_expiry()
    eventkit.take(services)


def _heard(services, step) -> list[tuple[str, str, list[int]]]:
    return [(e.name, e.role, eventto.accounts(services, e)) for e in eventto.fresh(services, step)]


# ── подписки ─────────────────────────────────────────────────────────────────

def test_the_extension_on_the_module_tells_the_owner_and_the_holder(services, fake_awg, make_active_client):
    owner, _dc = _lent(services, make_active_client, 7801, 7802, period_kind="month")
    _expired(services, owner)
    got = _heard(services, lambda: services.agent.subscription.extend(owner.id, "month", False))
    assert sorted(got) == sorted([(ev.name(ev.evt_subscription_extended, "dated"), "user", [7801]),
                                  (ev.name(ev.evt_subscription_extended, "dated"), "holder", [7802])]), got


def test_the_extension_with_the_owner_silent_tells_only_the_holder(services, fake_awg, make_active_client):
    owner, _dc = _lent(services, make_active_client, 7803, 7804, period_kind="month")
    _expired(services, owner)
    got = _heard(services, lambda: services.agent.subscription.extend(owner.id, "month", False, owner=False))
    assert got == [(ev.name(ev.evt_subscription_extended, "dated"), "holder", [7804])], got


def test_a_refused_extension_says_nothing(services, make_active_client):
    c = make_active_client(name="k", tg_id=7805)
    with pytest.raises(ApiError):
        eventto.fresh(services, lambda: services.agent.subscription.extend(c.id, "no-such-kind", False))
    assert eventkit.queued(services, ev.evt_subscription_extended) == []


def test_the_dates_on_the_module_say_the_term_changed_only_on_the_edit_screen(services, make_active_client):
    c = make_active_client(name="d", tg_id=7806, period_kind="month")
    end = timeutil.to_iso(timeutil.now() + datetime.timedelta(days=40))
    start = timeutil.now_iso()
    assert _heard(services, lambda: services.agent.subscription.dates_put(c.id, start, end)) == []
    got = _heard(services, lambda: services.agent.subscription.dates_put(c.id, start, end, changed=True))
    assert got == [(ev.name(ev.evt_profile_terms_changed, "period"), "user", [7806])], got
    assert _heard(services, lambda: services.agent.subscription.dates_put(
        c.id, start, end, owner=False, changed=True)) == []


def test_the_resume_on_the_module_names_who_lifted_it_by_the_actor(services, fake_awg, make_active_client):
    owner, _dc = _lent(services, make_active_client, 7807, 7808)
    services.enter_pause(owner.id, 2)
    eventkit.take(services)
    with acting("telegram:7807"):
        got = eventto.fresh(services, lambda: services.agent.subscription.resume(owner.id))
    assert [(e.name, e.role, eventto.accounts(services, e)) for e in got] == [
        (ev.name(ev.evt_subscription_resumed, "by_owner"), "holder", [7808])], got


def test_the_resume_by_the_admin_tells_the_owner_only_when_asked(services, fake_awg, make_active_client):
    owner, _dc = _lent(services, make_active_client, 7809, 7810)
    services.enter_pause(owner.id, 2)
    eventkit.take(services)
    got = _heard(services, lambda: services.agent.subscription.resume(owner.id, owner=True))
    assert sorted(got) == sorted([(ev.name(ev.evt_subscription_resumed, "by_admin"), "holder", [7810]),
                                  (ev.name(ev.evt_subscription_resumed, "by_admin"), "user", [7809])]), got
    services.enter_pause(owner.id, 2)
    eventkit.take(services)
    assert _heard(services, lambda: services.agent.subscription.resume(owner.id, tell=False)) == []


def test_the_code_resume_held_back_is_said_later_and_once(services, fake_awg, make_active_client):
    owner, _dc = _lent(services, make_active_client, 7811, 7812)
    _ok, _days, _notes, code = services.enter_pause(owner.id, 2)
    eventkit.take(services)
    held: list = []
    assert eventto.fresh(services, lambda: held.append(
        services.agent.subscription.resume_by_code(code, tell=False))) == []
    got = _heard(services, lambda: services.agent.subscription.say(held[0].tell, how="email_code"))
    assert sorted(got) == sorted([(ev.name(ev.evt_subscription_resumed, "email_code"), "holder", [7812]),
                                  (ev.name(ev.evt_subscription_resumed, "email_code"), "user", [7811])]), got


# ── блокировки ───────────────────────────────────────────────────────────────

def test_the_device_block_on_the_module_names_the_admin_only_when_a_person_pressed(
        services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7821, 7822)
    with acting(f"telegram:{ADMIN}"):
        pressed = eventto.fresh(services, lambda: services.agent.blocks.device_block(
            dc.device_id, "admin_notified", True))
    assert sorted((e.role, eventto.accounts(services, e), e.fields["by_admin"]) for e in pressed) == [
        ("holder", [7822], True), ("user", [7821], True)]
    services.agent.blocks.device_unblock(dc.device_id, "admin_notified", False)
    own = eventto.fresh(services, lambda: services.agent.blocks.device_block(dc.device_id, "admin_notified", True))
    assert {e.fields["by_admin"] for e in own} == {False} and len(own) == 2


def test_the_holders_block_tells_the_owner_the_holders_name_as_read_before(services, fake_awg, make_active_client):
    from awgbot.util.textfmt.base import holder_name
    owner, dc = _lent(services, make_active_client, 7823, 7824)
    before = services.db.get_device(dc.device_id)
    with acting("telegram:7824"):
        [e] = eventto.fresh(services, lambda: services.agent.blocks.device_block(dc.device_id, "user", True))
    assert (e.name, e.role, eventto.accounts(services, e)) == (
        ev.name(ev.evt_profile_blocked, "device_by_holder"), "user", [7823])
    assert e.fields["holder"] == {"id": before.holder_client_id, "name": holder_name(before)}
    assert e.fields["profile"] == {"id": owner.id, "name": "o"}
    assert e.fields["device"] == {"id": dc.device_id, "name": "DUMMY-phone"}


def test_a_silent_block_on_the_module_says_nothing(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7825, 7826)
    assert _heard(services, lambda: services.agent.blocks.profile_block(owner.id, "admin_silent", False)) == []
    got = _heard(services, lambda: services.agent.blocks.profile_unblock(owner.id, "admin_silent", True))
    assert sorted(got) == sorted([(ev.name(ev.evt_profile_unblocked, "profile"), "user", [7825]),
                                  (ev.name(ev.evt_profile_unblocked, "profile"), "holder", [7826])]), got


# ── трафик ───────────────────────────────────────────────────────────────────

def test_the_limits_tick_on_the_module_tells_owner_and_holder(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7831, 7832)
    services.set_device_traffic_limit(dc.device_id, 100)
    services.db.add_traffic_bulk([(dc.device_id, 70, 60)])
    got = _heard(services, services.agent.traffic.limits_tick)
    assert sorted(got) == sorted([(ev.name(ev.evt_traffic_quota_exceeded, "handed_device"), "user", [7831]),
                                  (ev.name(ev.evt_traffic_quota_exceeded, "device"), "holder", [7832])]), got
    assert _heard(services, services.agent.traffic.limits_tick) == [], "о том же исчерпании — второй раз"


def test_the_month_reset_on_the_module_tells_the_owner_and_the_holder(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7833, 7834, traffic_limit=10 * GB)
    own = services.add_device(owner.id, "DUMMY-own")
    services.set_device_traffic_limit(dc.device_id, 3 * GB)
    services.set_device_traffic_limit(own.device_id, 2 * GB)
    services.db.set_state("last_monthly_reset", "2020-01")
    got = {e.role: e for e in eventto.fresh(services, lambda: services.agent.traffic.month_reset(
        timeutil.now().strftime("%Y-%m")))}
    assert set(got) == {"user", "holder"}
    assert eventto.accounts(services, got["user"]) == [7833]
    assert eventto.accounts(services, got["holder"]) == [7834]
    assert got["user"].fields["devices"] == [{"id": own.device_id, "name": "DUMMY-own"}]
    assert got["user"].fields["device_limits"] == [2 * GB] and got["user"].fields["limit"] == 10 * GB
    assert got["holder"].fields["devices"] == [{"id": dc.device_id, "name": "DUMMY-phone"}]
    assert got["holder"].fields["device_limits"] == [3 * GB]


@pytest.mark.parametrize("notify, tg, told", [(True, 7835, True), (False, 7836, False), (True, ADMIN, False)])
def test_the_profile_limit_tells_the_owner_by_the_toggle(services, make_active_client, notify, tg, told):
    c = make_active_client(name="t", tg_id=tg, traffic_limit=5 * GB)
    got = eventto.fresh(services, lambda: services.set_client_traffic_limit(c.id, 7 * GB, notify=notify))
    assert bool(got) is told
    if told:
        [e] = got
        assert (e.name, eventto.accounts(services, e)) == (ev.name(ev.evt_profile_terms_changed, "traffic_limit"),
                                                           [tg])
        assert e.fields == {"profile": {"id": c.id, "name": "t"}, "before": 5 * GB, "after": 7 * GB}
        assert eventto.fresh(services, lambda: services.agent.traffic.limit_profile_put(
            c.id, 7 * GB, notify=True)) == [], "предел не изменился — говорить не о чем"


def test_the_profile_limit_on_the_module_says_nothing_by_default(services, make_active_client):
    c = make_active_client(name="q", tg_id=7837, traffic_limit=5 * GB)
    assert eventto.fresh(services, lambda: services.agent.traffic.limit_profile_put(c.id, 9 * GB)) == []


# ── профили ──────────────────────────────────────────────────────────────────

def test_the_seat_limit_on_the_module_tells_only_when_asked_and_changed(services, make_active_client):
    c = make_active_client(name="s", tg_id=7841, device_limit=3)
    assert eventto.fresh(services, lambda: services.agent.users.limit_put(c.id, 4)) == []
    [e] = eventto.fresh(services, lambda: services.agent.users.limit_put(c.id, 6, notify=True))
    assert (e.name, eventto.accounts(services, e)) == (ev.name(ev.evt_profile_terms_changed, "device_limit"), [7841])
    assert e.fields == {"profile": {"id": c.id, "name": "s"}, "before": 4, "after": 6}
    assert eventto.fresh(services, lambda: services.agent.users.limit_put(c.id, 6, notify=True)) == []


def test_the_seat_added_with_a_moved_device_says_nothing_of_the_limit(services, fake_awg, make_active_client):
    a = make_active_client(name="a", tg_id=7842, device_limit=3)
    b = make_active_client(name="b", tg_id=7843, device_limit=1)
    services.add_device(b.id, "occupied")
    dc = services.add_device(a.id, "DUMMY-d")
    services.reassign_device(dc.device_id, b.id, add_slot=True)
    assert services.db.get_client(b.id).device_limit == 2
    assert eventkit.queued(services, ev.evt_profile_terms_changed) == []


def test_the_profile_is_renamed_by_the_module(services, make_active_client):
    c = make_active_client(name="old", tg_id=7844)
    got = services.agent.users.name_put(c.id, "DUMMY-new")
    assert got.name == "DUMMY-new" and services.db.get_client(c.id).name == "DUMMY-new"
    with pytest.raises(ApiError) as e:
        services.agent.users.name_put(c.id + 1000, "DUMMY-x")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_profile")


# ── устройства ───────────────────────────────────────────────────────────────

def test_the_removal_with_notify_tells_the_holder_that_the_admin_removed_it(services, fake_awg, make_active_client):
    _owner, dc = _lent(services, make_active_client, 7851, 7852)
    got = _heard(services, lambda: services.agent.devices.remove(dc.device_id, notify=True))
    assert got == [(ev.name(ev.evt_device_removed, "by_admin"), "holder", [7852])], got
    [e] = eventkit.queued(services, ev.evt_device_removed)
    assert e.fields == {"device": {"id": dc.device_id, "name": "DUMMY-phone"}}


def test_the_removal_without_notify_or_holder_says_nothing(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7853, 7854)
    own = services.add_device(owner.id, "DUMMY-own")
    assert _heard(services, lambda: services.agent.devices.remove(dc.device_id)) == []
    assert _heard(services, lambda: services.agent.devices.remove(own.device_id, notify=True)) == []


def test_the_move_with_notify_tells_the_recipient_the_donor_and_the_former_holder(
        services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7855, 7856)
    b = make_active_client(name="b", tg_id=7857, device_limit=3)
    got = {e.variant: e for e in eventto.fresh(services, lambda: services.agent.devices.move(
        dc.device_id, b.id, notify=True))}
    assert set(got) == {"to", "from", "holder"}
    assert (got["to"].role, eventto.accounts(services, got["to"])) == ("user", [7857])
    assert (got["from"].role, eventto.accounts(services, got["from"])) == ("user", [7855])
    assert (got["holder"].role, eventto.accounts(services, got["holder"])) == ("holder", [7856])
    assert got["to"].fields == {"device": {"id": dc.device_id, "name": "DUMMY-phone"},
                                "to": {"id": b.id, "name": "b"}, "used": 1, "limit": 3}
    assert got["from"].fields["from"] == {"id": owner.id, "name": "o"} and got["from"].fields["used"] == 0


def test_the_move_into_the_admins_profile_with_a_seat_speaks_to_the_admin_role(
        services, fake_awg, make_active_client):
    services.ensure_admin_client()
    admin = services.admin_client()
    services.set_device_limit(admin.id, 1)
    services.add_device(admin.id, "DUMMY-mine")
    a = make_active_client(name="a", tg_id=7858)
    dc = services.add_device(a.id, "DUMMY-d")
    got = {e.variant: e for e in eventto.fresh(services, lambda: services.agent.devices.move(
        dc.device_id, admin.id, add_slot=True, notify=True))}
    assert set(got) == {"to_with_slot", "from"}
    assert got["to_with_slot"].role == "admin" and ADMIN in eventto.accounts(services, got["to_with_slot"])
    assert got["from"].role == "user"


def test_the_move_without_notify_says_nothing(services, fake_awg, make_active_client):
    _owner, dc = _lent(services, make_active_client, 7859, 7860)
    b = make_active_client(name="b", tg_id=7861, device_limit=3)
    assert _heard(services, lambda: services.agent.devices.move(dc.device_id, b.id)) == []
