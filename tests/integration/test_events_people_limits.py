"""События людей и устройств через настоящую (строгую) очередь: лимиты трафика, сроки и
продление подписки, ручные блокировки, пропавший пир, правка условий профиля. Кому
(аккаунты, на которые событие доставит интерфейс Telegram, — те же, что у прежнего
уведомления), с какими полями и кнопками, сколько раз; тумблер «уведомить» экрана правки и
«нажавшему — итог на экране» — те же правила, что у прежнего пути.

Цена ошибки: после перевода места на очередь человек не узнаёт о своём доступе (адресат не
тот), узнаёт о том, о чём администратор решил промолчать, событие не сходится с каталогом
(в работе — запасная строка администратору вместо слов человеку) или приходит дважды.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.agent.enums import SubStatus
from awgbot.bot import keyboards as kb
from awgbot.bot import notifier
from awgbot.bot.events import markup
from awgbot.common import config, settings
from awgbot.domain.services import BYTES_PER_GB as GB
from awgbot.proto import events as ev
from awgbot.util import timeutil
from tests import eventkit, eventto

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID


def _lent(services, make_active_client, owner_tg, holder_tg, name="DUMMY-phone", **kw):
    owner = make_active_client(name="o", tg_id=owner_tg, **kw)
    dc = services.add_device(owner.id, name)
    services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg)
    return owner, dc


def _by_account(services, events) -> dict:
    return {tg: e for e in events for tg in eventto.accounts(services, e)}


def _period(services, client, start, end, kind):
    services.db.update_client_fields(client.id, period_start=timeutil.to_iso(start),
                                     period_end=timeutil.to_iso(end), period_kind=kind,
                                     status=SubStatus.ACTIVE)


# ── лимиты трафика ───────────────────────────────────────────────────────────

def test_a_lent_device_over_its_limit_tells_the_owner_and_the_holder_each_their_variant(
        services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7301, 7302)
    services.set_device_traffic_limit(dc.device_id, 100)
    services.db.add_traffic_bulk([(dc.device_id, 70, 60)])
    got = _by_account(services, eventto.fresh(services, services.check_traffic_limits))
    assert set(got) == {7301, 7302}, got
    assert (got[7301].name, got[7301].role) == (ev.name(ev.evt_traffic_quota_exceeded, "handed_device"), "user")
    assert (got[7302].name, got[7302].role) == (ev.name(ev.evt_traffic_quota_exceeded, "device"), "holder")
    for e in got.values():
        assert e.fields["device"] == {"id": dc.device_id, "name": "DUMMY-phone"}
        assert e.fields["profile"] == {"id": owner.id, "name": "o"} and e.actions == ()
        assert timeutil.parse_iso(e.fields["until"]).day == 1, "доступ приостановлен до 1-го числа"
    assert eventto.fresh(services, services.check_traffic_limits) == [], "о том же исчерпании — второй раз"


def test_the_bonus_tells_the_owner_and_the_admin_with_the_rule_in_the_fields(
        services, fake_awg, make_active_client, monkeypatch):
    real = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: "10% 50" if k == "limits.traffic_bonus_gb" else real(k, d))
    c = make_active_client(name="b", tg_id=7303)
    dc = services.add_device(c.id, "DUMMY-pad")
    services.set_client_traffic_limit(c.id, 100 * GB)
    services.db.add_traffic_bulk([(dc.device_id, 101 * GB, 0)])
    got = eventto.fresh(services, services.check_traffic_limits, ev.evt_traffic_bonus_granted)
    assert sorted((e.role, eventto.accounts(services, e)[0]) for e in got) == [("admin", ADMIN), ("user", 7303)]
    for e in got:
        assert (e.fields["amount"], e.fields["limit"]) == (10 * GB, 100 * GB)
        assert (e.fields["bonus_kind"], e.fields["bonus_pct"], e.fields["bonus_cap"]) == ("pct_cap", 10, 50)


def test_the_profile_warning_goes_to_the_owner_only(services, fake_awg, make_active_client):
    c = make_active_client(name="w", tg_id=7304)
    dc = services.add_device(c.id, "DUMMY-own")
    services.set_client_traffic_limit(c.id, 100 * GB)
    warn = settings.get_int("limits.traffic_warn_percent", 80)
    services.db.add_traffic_bulk([(dc.device_id, (warn + 5) * GB, 0)])
    [e] = eventto.fresh(services, services.check_traffic_limits)
    assert (e.name, e.role, eventto.accounts(services, e)) == (
        ev.name(ev.evt_traffic_quota_warning, "profile"), "user", [7304])
    assert e.fields == {"profile": {"id": c.id, "name": "w"}, "percent": warn}


# ── сроки подписки ───────────────────────────────────────────────────────────

def test_expiry_tells_the_owner_the_admin_and_the_holder_with_their_own_buttons(
        services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7311, 7312, period_kind="month")
    now = timeutil.now()
    _period(services, owner, now - datetime.timedelta(days=31), now - datetime.timedelta(minutes=5), "month")
    got = eventto.fresh(services, services.check_expiry)
    assert [(e.kind, e.role) for e in got] == [(ev.evt_subscription_expired, r) for r in ("user", "admin", "holder")]
    user, admin, holder = got
    assert eventto.accounts(services, user) == [7311] and eventto.accounts(services, holder) == [7312]
    assert markup.of(user.actions, user.fields) == notifier.action_markup(("sub", 0))
    assert markup.of(admin.actions, admin.fields) == notifier.action_markup(("extend", owner.id))
    assert markup.of(holder.actions, holder.fields) == kb.hide_only()
    assert holder.fields == {"profile": {"id": owner.id, "name": "o"}, "device": {"id": dc.device_id,
                                                                                  "name": "DUMMY-phone"}}
    assert eventto.fresh(services, services.check_expiry) == [], "«истекла» второй раз"


def test_the_grace_offer_keeps_the_subscription_button_under_the_grace_one(services, make_active_client):
    c = make_active_client(name="g", tg_id=7313, period_kind="year")
    now = timeutil.now()
    _period(services, c, now - datetime.timedelta(days=364), now + datetime.timedelta(hours=20), "year")
    got = eventto.fresh(services, services.check_expiry, ev.evt_subscription_expires_soon)
    [offer] = [e for e in got if e.role == "user"]
    [admin] = [e for e in got if e.role == "admin"]
    days = settings.get_int("grace.grace_days", 14)
    assert offer.variant == "grace_offer" and offer.fields["grace_days"] == days
    assert offer.fields["left"] == (offer.fields["left"] // 60) * 60 and offer.fields["label"]
    assert markup.of(offer.actions, offer.fields) == notifier.action_markup(("sub", 0), kb.grace_offer(c.id, days))
    assert admin.variant == "plain" and markup.of(admin.actions, admin.fields) == notifier.action_markup(
        ("extend", c.id))


def test_the_recount_after_a_restore_says_nothing_and_still_expires(services, fake_awg, make_active_client):
    c = make_active_client(name="r", tg_id=7314, period_kind="month")
    now = timeutil.now()
    _period(services, c, now - datetime.timedelta(days=31), now - datetime.timedelta(minutes=5), "month")
    assert eventto.fresh(services, lambda: services.check_expiry(tell=False)) == []
    assert services.db.get_client(c.id).status == SubStatus.EXPIRED


def test_the_former_block_by_expiry_tells_the_holder(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7315, 7316)
    [e] = eventto.fresh(services, lambda: services._block_client(services.db.get_client(owner.id)))
    assert (e.kind, e.role, eventto.accounts(services, e), e.actions) == (ev.evt_subscription_expired, "holder",
                                                                          [7316], ())


# ── продление и правка дат ───────────────────────────────────────────────────

def test_the_extension_of_an_expired_profile_tells_the_owner_and_the_holder(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7321, 7322, period_kind="month")
    now = timeutil.now()
    _period(services, owner, now - datetime.timedelta(days=31), now - datetime.timedelta(minutes=5), "month")
    services.check_expiry()
    eventkit.take(services)
    got = _by_account(services, eventto.fresh(services, lambda: services.extend_period(owner.id, "month", False)))
    assert set(got) == {7321, 7322}
    assert (got[7321].kind, got[7321].variant, got[7321].role) == (ev.evt_subscription_extended, "dated", "user")
    assert got[7321].fields["end"] and got[7321].fields["credit_kind"] == "month"
    assert (got[7322].kind, got[7322].variant, got[7322].role) == (ev.evt_subscription_extended, "dated", "holder")


def test_the_toggle_off_keeps_the_owner_silent_and_the_holder_told(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7323, 7324, period_kind="month")
    now = timeutil.now()
    _period(services, owner, now - datetime.timedelta(days=31), now - datetime.timedelta(minutes=5), "month")
    services.check_expiry()
    eventkit.take(services)
    said = eventto.heard(services, lambda: services.extend_period(owner.id, "month", False, owner=False).notifications)
    assert said == [(ev.name(ev.evt_subscription_extended, "dated"), 7324)], said


def test_new_dates_without_a_status_change_say_only_that_the_term_changed(services, make_active_client):
    c = make_active_client(name="d", tg_id=7325, period_kind="month")
    end = timeutil.now() + datetime.timedelta(days=40)
    said = eventto.fresh(services, lambda: services.set_subscription_dates(c.id, timeutil.now(), end, changed=True))
    assert [(e.name, e.role) for e in said] == [(ev.name(ev.evt_profile_terms_changed, "period"), "user")]
    assert timeutil.parse_iso(said[0].fields["end"]) == end.replace(microsecond=0)
    assert markup.of(said[0].actions, said[0].fields) == notifier.action_markup(("sub", 0))
    assert eventto.fresh(services, lambda: services.set_subscription_dates(c.id, timeutil.now(), end)) == [], \
        "без экрана правки домен о сроке не говорит"
    assert eventto.fresh(services, lambda: services.set_subscription_dates(c.id, timeutil.now(), end, owner=False,
                                                                          changed=True)) == []


def test_new_dates_in_the_past_say_expired_and_not_that_the_term_changed(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7326, 7327)
    past = timeutil.now() - datetime.timedelta(days=1)
    got = eventto.heard(services, lambda: services.set_subscription_dates(
        owner.id, past - datetime.timedelta(days=30), past, changed=True)[2])
    assert sorted(got) == sorted([(ev.evt_subscription_expired, 7327), (ev.evt_subscription_expired, 7326)]), got


# ── ручные блокировки ────────────────────────────────────────────────────────

def test_the_admin_device_block_tells_owner_and_holder_and_names_the_admin(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7331, 7332)
    got = _by_account(services, eventto.fresh(services, lambda: services.block_device_manual(
        dc.device_id, DeviceBlock.ADMIN_NOTIFIED, True, actor_tg=ADMIN)))
    assert set(got) == {7331, 7332}
    assert [(got[t].role, got[t].fields["by_admin"]) for t in (7331, 7332)] == [("user", True), ("holder", True)]
    assert {got[t].name for t in got} == {ev.name(ev.evt_profile_blocked, "device_by_admin")}


def test_the_holders_own_block_tells_the_owner_who_did_it_and_not_the_holder(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7333, 7334)
    [e] = eventto.fresh(services, lambda: services.block_device_manual(dc.device_id, DeviceBlock.USER, True,
                                                                       actor_tg=7334))
    assert (e.name, e.role, eventto.accounts(services, e)) == (
        ev.name(ev.evt_profile_blocked, "device_by_holder"), "user", [7333])
    holder = services.db.get_device(dc.device_id).holder_client_id
    assert e.fields["holder"]["id"] == holder and e.fields["device"]["name"] == "DUMMY-phone"


def test_the_profile_unblock_tells_the_owner_and_the_holder(services, fake_awg, make_active_client):
    owner, dc = _lent(services, make_active_client, 7335, 7336)
    services.block_client_manual(owner.id, ClientBlock.ADMIN_NOTIFIED, notify=False)
    got = _by_account(services, eventto.fresh(services, lambda: services.unblock_client_manual(
        owner.id, ClientBlock.ADMIN_NOTIFIED, notify=True)))
    assert {t: (e.name, e.role) for t, e in got.items()} == {
        7335: (ev.name(ev.evt_profile_unblocked, "profile"), "user"),
        7336: (ev.name(ev.evt_profile_unblocked, "profile"), "holder")}
    assert got[7336].fields["device"] == {"id": dc.device_id, "name": "DUMMY-phone"} and "device" not in got[7335].fields


# ── пропавший пир ────────────────────────────────────────────────────────────

def test_a_peer_gone_from_the_config_tells_the_admin_and_the_holder(services, fake_awg, make_active_client,
                                                                     monkeypatch, core_inproc):
    from awgbot.infra import awg
    owner, dc = _lent(services, make_active_client, 7341, 7342)
    core_inproc.awg().put(config.AWG_INTERFACE, "[Interface]\nPrivateKey = DUMMY\nListenPort = 43125\n")
    monkeypatch.setattr(awg, "read_clients_table", lambda: [], raising=False)
    got: list = []
    for _ in range(config.MISSING_SWEEPS_THRESHOLD):
        got += eventto.fresh(services, services.reconcile_peers, ev.evt_interface_config_changed_outside)
    assert services.db.get_device(dc.device_id) is None
    assert [(e.variant, e.role) for e in got] == [("peer_gone", "admin"), ("peer_gone", "holder")], got
    assert got[0].fields == {"device": "DUMMY-phone", "profile": {"id": owner.id, "name": "o"}}
    assert got[1].fields == {"device": "DUMMY-phone"} and eventto.accounts(services, got[1]) == [7342]


# ── правка условий с экрана ──────────────────────────────────────────────────

@pytest.mark.parametrize("notify, tg, told", [(True, 7351, True), (False, 7352, False), (True, ADMIN, False)])
def test_the_terms_change_follows_the_toggle_and_skips_the_admin(services, make_active_client, notify, tg, told):
    from awgbot.bot.handlers.admin.clients import notify as nt
    c = make_active_client(name="t", tg_id=tg, device_limit=3)
    before = {e.seq for e in eventkit.queued(services)}
    services.set_device_limit(c.id, 5, notify=notify)
    got = [e for e in eventkit.queued(services) if e.seq not in before]
    services.ensure_admin_client()                      # агент знает администратора, как после старта службы
    seen = services.agent.users.get(c.id)               # профиль глазами экрана: отметка администратора — у агента
    assert bool(got) is told and nt.tells_owner(seen, notify) is told
    if told:
        assert eventto.accounts(services, got[0]) == [tg] and got[0].fields["after"] == 5
