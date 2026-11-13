"""Слова модулей людей, которые прежде писал бот сам, и то, что держатель видит о владельце.

- `devices.add(…, notify=True)` от администратора (и вызов без актора — свой процесс) — владельцу
  `evt_device_added.by_admin`: устройство (номер того, чей конфиг выдают), места после добавления, кнопки
  каталога (ряд выдачи — `open:device`); профилю администратора, служебному и без `notify` — ничего;
  пользователь, заводящий себе, «администратор добавил» не слышит;
- `users.limit_put(…, notify=True, plain=True)` — то же «изменено число мест», что без `plain`, но без
  кнопки подписки (`actions` пусто); без `plain` — кнопки каталога; число не изменилось — ничего;
- `subscription.extend` вида, которого нет в настройках, — `failed{why: kind, kind}`: слова называют вид;
- `devices.donor` — владелец переданного устройства глазами держателя: причины профиля, статус, конец
  периода, вид приостановки; держателю — только по переданному ему устройству, чужое — `denied{owner}`.

Цена ошибки: бот и агент оба пишут владельцу — два сообщения; кнопка «💳 Подписка» под словом о месте,
которое администратор добавил под новое устройство; держатель видит профиль чужого владельца.
"""
from __future__ import annotations

import pytest

from awgbot.bot.events import markup
from awgbot.bot import keyboards as kb
from awgbot.common import config
from awgbot.domain.services.agentwire import acting
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from tests import eventkit, eventto

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID


def _said(services, actor: str | None, step) -> list:
    if actor is None:
        return eventto.fresh(services, step)
    with acting(actor):
        return eventto.fresh(services, step)


# ── новое устройство от администратора ───────────────────────────────────────

@pytest.mark.parametrize("actor", [f"telegram:{ADMIN}", None], ids=["admin", "own-process"])
def test_a_device_the_admin_adds_tells_the_owner_with_the_seats_after(services, fake_awg, make_active_client, actor):
    services.ensure_admin_client()
    owner = make_active_client(name="o", tg_id=7971, device_limit=3)
    services.add_device(owner.id, "DUMMY-own")
    eventkit.take(services)
    got: list = []
    [e] = _said(services, actor, lambda: got.append(services.agent.devices.add(owner.id, "DUMMY-tab", notify=True)))
    assert (e.name, e.role, eventto.accounts(services, e)) == (ev.name(ev.evt_device_added, "by_admin"), "user", [7971])
    assert e.fields == {"profile": {"id": owner.id, "name": "o"}, "device": {"id": got[0].id, "name": "DUMMY-tab"},
                        "used": 2, "limit": 3}
    # кнопки — ряд выдачи нового устройства (как прежнее слово бота)
    assert markup.of(e.actions, e.fields) == kb.added_by_admin(got[0].id)


def test_without_notify_the_admin_adding_says_nothing(services, fake_awg, make_active_client):
    services.ensure_admin_client()
    owner = make_active_client(name="o", tg_id=7972)
    eventkit.take(services)
    assert _said(services, f"telegram:{ADMIN}", lambda: services.agent.devices.add(owner.id, "DUMMY-tab")) == []


def test_the_admins_own_profile_and_a_user_adding_for_himself_hear_nothing(services, fake_awg, make_active_client):
    own = services.ensure_admin_client()
    user = make_active_client(name="u", tg_id=7973, device_limit=3)
    eventkit.take(services)
    assert _said(services, f"telegram:{ADMIN}",
                 lambda: services.agent.devices.add(int(own), "DUMMY-mine", notify=True)) == []
    assert _said(services, "telegram:7973",
                 lambda: services.agent.devices.add(user.id, "DUMMY-mine", notify=True)) == []
    assert {d.name for d in services.db.list_devices(user.id)} == {"DUMMY-mine"}


# ── место под новое устройство ───────────────────────────────────────────────

def test_the_seat_for_a_new_device_is_the_same_word_without_the_subscription_button(services, make_active_client):
    services.ensure_admin_client()
    owner = make_active_client(name="o", tg_id=7974, device_limit=1)
    eventkit.take(services)
    [plain] = _said(services, f"telegram:{ADMIN}",
                    lambda: services.agent.users.limit_put(owner.id, 2, notify=True, plain=True))
    [full] = _said(services, f"telegram:{ADMIN}", lambda: services.agent.users.limit_put(owner.id, 3, notify=True))
    assert (plain.name, plain.role, eventto.accounts(services, plain)) == (
        ev.name(ev.evt_profile_terms_changed, "device_limit"), "user", [7974])
    assert (plain.fields["before"], plain.fields["after"], tuple(plain.actions)) == (1, 2, ())
    assert markup.of(plain.actions, plain.fields) == kb.hide_only()
    assert (full.fields["before"], full.fields["after"], tuple(full.actions)) == (2, 3, ("open:subscription",))
    assert eventto.shown(services, plain) == eventto.shown(services, full).replace("2 → 3", "1 → 2")


def test_an_unchanged_seat_count_says_nothing_even_plain(services, make_active_client):
    services.ensure_admin_client()
    owner = make_active_client(name="o", tg_id=7975, device_limit=2)
    eventkit.take(services)
    assert _said(services, f"telegram:{ADMIN}",
                 lambda: services.agent.users.limit_put(owner.id, 2, notify=True, plain=True)) == []


# ── продление: вид, которого нет в настройках ────────────────────────────────

def test_an_unknown_period_kind_names_the_kind(services, make_active_client):
    owner = make_active_client(name="o", tg_id=7976)
    with pytest.raises(ApiError) as e:
        services.agent.subscription.extend(owner.id, "decade", True)
    assert (e.value.name, e.value.data) == ("failed", {"why": "kind", "kind": "decade"})


# ── владелец глазами держателя ───────────────────────────────────────────────

def _lent(services, make_active_client, owner_tg, holder_tg):
    owner = make_active_client(name="Вася", tg_id=owner_tg, device_limit=3)
    dc = services.add_device(owner.id, "DUMMY-lent")
    res = services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg)
    assert res.ok, res.reason
    return owner, dc.device_id


def test_the_donor_read_gives_the_owners_reasons_status_end_and_pause(services, fake_awg, make_active_client):
    from awgbot.agent.blocks import ClientBlock
    owner, device = _lent(services, make_active_client, 7977, 7978)
    services.block_client_manual(owner.id, ClientBlock.ADMIN_NOTIFIED, True)
    sub = services.agent.subscription.get(owner.id)
    got = services.agent.devices.donor(device)
    assert (got.profile, got.name, got.status, got.end, got.pause) == (owner.id, "Вася", sub.status, sub.end, None)
    assert "admin_notified" in got.blocked
    with pytest.raises(ApiError) as e:
        services.agent.devices.donor(999999)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_device")


def test_the_donor_read_shows_a_running_pause_by_its_kind(services, fake_awg, make_active_client):
    owner, device = _lent(services, make_active_client, 7979, 7980)
    services.agent.subscription.pause(owner.id, 3)
    got = services.agent.devices.donor(device)
    assert (got.pause, "paused" in got.blocked) == ("user", True)


async def test_the_holder_reads_the_donor_of_a_held_device_only(services, fake_awg, make_active_client):
    from awgbot.bot.agent import scope
    from tests.botagent import client_of
    owner, device = _lent(services, make_active_client, 7981, 7982)
    stranger_owner = make_active_client(name="Маша", tg_id=7983)
    foreign = services.add_device(stranger_owner.id, "DUMMY-foreign").device_id
    agent = client_of(services)
    with scope("telegram:7982", None):
        got = await agent.devices.donor(device)
        assert got.profile == owner.id
        with pytest.raises(ApiError) as e:
            await agent.devices.donor(foreign)
    assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")
