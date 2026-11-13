"""Гость-держатель и старая «Выдать конфиг» через диспетчер роли над настоящим агентом (как в сборке процесса).

- гость: главная, «📱 Устройства», карточка, выдача — над агентом (экраны bot/screens/held, к прежнему
  слою не ходят); удаление переданного — действие агента от `telegram:<номер гостя>`, владельцу — событием;
- реестр экранов гостя в событии (ссылка /start dev-<номер>) — над агентом;
- администратор: старая кнопка «Выдать конфиг» — карточка профиля над агентом (как «👤» в списке).

Цена ошибки: экран, снова собранный прежним слоем, держит его живым там, где его уже не ищут; бот и
агент оба пишут владельцу — два сообщения.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import ClientCB, DelDeviceCB, FriendCB
from awgbot.bot.screens import held as hs
from awgbot.bot.screens import profcard
from awgbot.common import config
from awgbot.proto import events as ev
from tests import eventkit
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
OWNER, GUEST = 5280, 5281


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def world(services, make_active_client):
    services.ensure_admin_client()
    owner = make_active_client(name="Вася", tg_id=OWNER, device_limit=3)
    devices = [services.add_device(owner.id, n).device_id for n in ("DUMMY-a", "DUMMY-b")]
    for d in devices:
        assert services.activate_friend(services.make_device_friendly(d), tg_id=GUEST, tg_name="Артём").ok
    eventkit.take(services)
    return owner, devices


@pytest.fixture()
def spied(monkeypatch, services):
    seen: list[str] = []
    for name in ("main", "listing", "card"):
        real = getattr(hs, name)

        def spy(*a, _real=real, _name=name, **k):
            seen.append(_name)
            return _real(*a, **k)
        monkeypatch.setattr(hs, name, spy)

    from awgbot.bot.handlers import friend

    def legacy(*_a, **_k):
        raise AssertionError("экран гостя собран прежним слоем")
    for name in ("guest_main_payload", "devices_payload", "card_payload", "held_one"):
        monkeypatch.setattr(friend, name, legacy)
    return seen


async def test_the_guest_screens_and_issue_go_over_the_agent(services, fake_awg, world, spied):
    _owner, (a, _b) = world
    chat = Chat(dispatcher_of("client", services), GUEST, name="Артём")
    await chat.say("/start")
    await chat.press(FriendCB(action="list").pack())
    await chat.press(FriendCB(action="open", device_id=a).pack())
    await chat.press(FriendCB(action="gen_link", device_id=a).pack())
    assert {"main", "listing", "card"} <= set(spied)
    assert any(c.body and "vpn://" in c.body for c in chat.calls), "ссылка не выдана"


async def test_the_guest_removal_is_an_agent_action_and_the_owner_hears_by_an_event(services, fake_awg, world,
                                                                                   spied):
    owner, (a, _b) = world
    chat = Chat(dispatcher_of("client", services), GUEST, name="Артём")
    await chat.press(DelDeviceCB(device_id=a, stage="confirm").pack())
    assert services.db.get_device(a) is None
    assert _journal(services) == [(f"telegram:{GUEST}", "devices.remove", f"device:{a}", "ok")]
    [e] = eventkit.queued(services, ev.evt_device_removed)
    assert (e.variant, e.role, e.fields["used"], e.fields["limit"]) == ("by_holder", "user", 1, 3)
    assert not [c for c in chat.calls if c.head.startswith("+ send") and f"чат tg {OWNER}" in c.head]
    assert services.db.get_client_by_tg(GUEST) is not None


async def test_a_screen_link_of_the_guest_is_drawn_over_the_agent(services, fake_awg, world, spied):
    _owner, (_a, b) = world
    chat = Chat(dispatcher_of("client", services), GUEST, name="Артём")
    await chat.say(f"/start dev-{b}")
    assert "card" in spied
    assert any(c.body and "DUMMY-b" in c.body for c in chat.calls)


async def test_the_old_issue_button_opens_the_profile_card_over_the_agent(services, world, monkeypatch):
    owner, _devices = world
    seen: list[int] = []
    real = profcard.card_data

    async def spy(agent, number):
        seen.append(int(number))
        return await real(agent, number)
    monkeypatch.setattr(profcard, "card_data", spy)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(ClientCB(action="gen_for", client_id=owner.id).pack())
    assert seen == [owner.id]
    assert any(c.body and "Вася" in c.body for c in chat.calls if c.head.startswith("= edit"))
