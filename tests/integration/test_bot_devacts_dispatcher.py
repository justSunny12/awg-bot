"""Действия с устройствами и паузой через диспетчер роли над настоящим агентом (как в сборке процесса):
охрана входа, мост реестра экранов, действия из чата в журнале агента от нажавшего.

- администратор: перенос, удаление и новое устройство (с местом под него — тем же действием) —
  действия агента от `telegram:<номер администратора>`; сторонам переноса бот сам не пишет — слово
  приходит событием, когда интерфейс его доставит; карточку после переноса реестр собирает над агентом;
- пользователь: удаление удерживаемого (у пользователя со своим профилем; владельцу — событием),
  своя блокировка, постановка и снятие паузы — действия агента от `telegram:<номер пользователя>`.

Цена ошибки: обработчик, снова позвавший прежний слой, держит его живым там, где его уже не ищут;
действие мимо журнала — кто что сделал, не найти; бот и агент оба пишут стороне — два сообщения.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import BlockCB, ClientCB, DelDeviceCB, PauseCB, ReassignCB
from awgbot.bot.screens import admdevices as adm
from awgbot.common import config
from awgbot.proto import events as ev
from tests import eventkit
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
OWNER, HOLDER, TARGET = 5260, 5261, 5262


def _journal(services) -> list[tuple[str, str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _sent_to(chat: Chat, uid: int) -> list:
    return [c for c in chat.calls if c.head.startswith("+ send") and f"чат tg {uid}" in c.head]


@pytest.fixture()
def world(services, make_active_client):
    services.ensure_admin_client()                     # то, что служба делает на старте
    owner = make_active_client(name="Вера", tg_id=OWNER, device_limit=3, period_kind="year")
    target = make_active_client(name="Олег", tg_id=TARGET, device_limit=1)
    services.add_device(target.id, "Занято")
    laptop = services.add_device(owner.id, "Ноут").device_id
    holder = make_active_client(name="Артём", tg_id=HOLDER, device_limit=2)       # держит со своим профилем
    services.add_device(holder.id, "Своё")
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=HOLDER).ok
    eventkit.take(services)
    return owner, target, laptop


async def test_the_admin_moves_over_the_agent_and_the_sides_hear_only_by_events(services, fake_awg, world,
                                                                                 monkeypatch):
    _owner, target, laptop = world
    built: list[int] = []
    real = adm.card

    async def spy(agent, number):
        built.append(int(number))
        return await real(agent, number)
    monkeypatch.setattr(adm, "card", spy)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(ReassignCB(device_id=laptop, client_id=target.id, stage="slot_yes"))
    assert services.db.get_device(laptop).client_id == target.id
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.move", f"device:{laptop}", "ok")]
    assert built == [laptop], "карточку после переноса собрал прежний слой"
    assert not [c for c in chat.calls if c.head.startswith("+ send")], "бот пишет сторонам сам"
    assert sorted(e.variant for e in eventkit.queued(services, ev.evt_device_reassigned)) == \
        ["from", "holder", "to_with_slot"]


async def test_the_admin_removes_over_the_agent_and_the_holder_hears_by_an_event(services, fake_awg, world):
    _owner, _target, laptop = world
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(DelDeviceCB(device_id=laptop, stage="confirm"))
    assert services.db.get_device(laptop) is None
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.remove", f"device:{laptop}", "ok")]
    [e] = eventkit.queued(services, ev.evt_device_removed)
    assert (e.variant, e.role) == ("by_admin", "holder")


async def test_the_seat_for_a_new_device_goes_with_the_device_and_the_owner_hears_by_events(services, fake_awg,
                                                                                           world):
    _owner, target, _laptop = world
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(ClientCB(action="add_device_slot", client_id=target.id))
    assert services.db.get_client(target.id).device_limit == 1 and _journal(services) == [], "место — до устройства"
    await chat.say("DUMMY-tab")
    assert services.db.get_client(target.id).device_limit == 2
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.add", f"profile:{target.id}", "ok")]
    [e] = eventkit.queued(services, ev.evt_profile_terms_changed)
    assert (e.variant, e.role, e.fields["before"], e.fields["after"], tuple(e.actions)) == (
        "device_limit", "user", 1, 2, ())          # место под новое устройство — без кнопки подписки
    [added] = eventkit.queued(services, ev.evt_device_added)
    assert added.seq > e.seq, "слово об устройстве — раньше слова о месте"
    assert (added.variant, added.fields["used"], added.fields["limit"]) == ("by_admin", 2, 2)
    assert not _sent_to(chat, TARGET), "бот пишет владельцу сам"


async def test_a_new_device_from_the_admin_is_an_agent_action_and_the_owner_hears_by_an_event(
        services, fake_awg, world):
    owner, _target, _laptop = world                     # 1 из 3: место есть
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(ClientCB(action="add_device", client_id=owner.id))
    await chat.say("DUMMY-tab")
    [dev] = [d for d in services.db.list_devices(owner.id) if d.name == "DUMMY-tab"]
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.add", f"profile:{owner.id}", "ok")]
    [e] = eventkit.queued(services, ev.evt_device_added)
    assert (e.variant, e.role, e.fields["device"], e.fields["used"], e.fields["limit"], tuple(e.actions)) == (
        "by_admin", "user", {"id": dev.id, "name": "DUMMY-tab"}, 2, 3, ("open:device",))
    assert not _sent_to(chat, OWNER), "бот пишет владельцу сам"


async def test_the_holder_removes_the_held_device_and_the_owner_hears_by_an_event(services, fake_awg, world):
    _owner, _target, laptop = world
    chat = Chat(dispatcher_of("client", services), HOLDER)
    await chat.press(DelDeviceCB(device_id=laptop, stage="confirm"))
    assert services.db.get_device(laptop) is None
    assert _journal(services) == [(f"telegram:{HOLDER}", "devices.remove", f"device:{laptop}", "ok")]
    [e] = eventkit.queued(services, ev.evt_device_removed)
    assert (e.variant, e.role) == ("by_holder", "user")
    assert not _sent_to(chat, OWNER), "бот пишет владельцу сам"


async def test_the_users_block_and_pause_are_agent_actions_from_the_presser(services, fake_awg, world):
    owner, _target, _laptop = world
    phone = services.add_device(owner.id, "Телефон").device_id
    chat = Chat(dispatcher_of("client", services), OWNER)
    await chat.press(BlockCB(target="dev", action="block", ref=phone, kind="user"))
    await chat.press(BlockCB(target="dev", action="menu_unblock", ref=phone, kind="user"))
    await chat.press(PauseCB(action="pick", ref=owner.id, days=3))
    assert services.db.get_client(owner.id).is_paused
    await chat.press(PauseCB(action="resume", ref=owner.id))
    assert not services.db.get_client(owner.id).is_paused
    assert [(actor, op) for actor, op, _t, _o in _journal(services)] == [
        (f"telegram:{OWNER}", "blocks.device_block"), (f"telegram:{OWNER}", "blocks.device_unblock"),
        (f"telegram:{OWNER}", "subscription.pause"), (f"telegram:{OWNER}", "subscription.resume")]
