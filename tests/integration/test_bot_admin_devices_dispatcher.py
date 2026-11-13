"""Устройства администратора через диспетчер над настоящим агентом (как в сборке процесса): охрана
входа, мост реестра экранов, действия из чата в журнале агента.

- карточка устройства пользователя собирается над агентом от `telegram:<номер администратора>`;
- переименование из чата — действие агента в журнале; карточку после ввода реестр собирает над
  агентом (мост видит клиента агента и ответ «кто я»);
- «📱 Мои устройства» после своего нового устройства — то же: действие агента и экран над агентом;
- карточка устройства-шлюза — карточка слота прежним слоем через мост, с пометкой «открыта
  нажатием в этом чате» (её «Назад» помнит «📱 Мои устройства»), как прежде.

Цена ошибки: мост, не видящий данных охраны, молча рисует экран прежним слоем — обработчик снова
держит прежний слой; карточка шлюза над агентом без слота — экран, которого не было.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import AdminSelfCB, DeviceCB, Menu
from awgbot.bot.handlers import common
from awgbot.bot.screens import admdevices as adm
from awgbot.common import config
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
UID = 5180


def _journal(services) -> list[tuple[str, str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def world(services, make_active_client, monkeypatch):
    services.ensure_admin_client()                     # то, что служба делает на старте
    monkeypatch.setattr(services, "_admin_device_added", lambda: None)
    vera = make_active_client(name="Вера", tg_id=UID)
    device = services.add_device(vera.id, "Старое").device_id
    built: list[tuple[str, int]] = []
    real = adm.card

    async def spy(agent, number):
        from awgbot.bot.agent import ids
        built.append((ids.actor(), int(number)))
        return await real(agent, number)
    monkeypatch.setattr(adm, "card", spy)
    return Chat(dispatcher_of("client", services), ADMIN), device, built


async def test_the_card_and_the_card_after_rename_are_built_over_the_agent(services, world):
    chat, device, built = world
    await chat.press(DeviceCB(action="open", device_id=device))
    await chat.press(DeviceCB(action="edit_name", device_id=device))
    await chat.say("Новое")
    assert services.db.get_device(device).name == "Новое"
    assert built == [(f"telegram:{ADMIN}", device)] * 2, "карточку собрал прежний слой"
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.rename", f"device:{device}", "ok")]


async def test_an_own_device_is_an_agent_action_and_my_devices_come_over_the_agent(services, world, monkeypatch):
    chat, _device, _built = world
    lists: list[int] = []
    real = adm.own_parts

    async def spy(agent, profile, chat_id):
        lists.append(int(profile))
        return await real(agent, profile, chat_id)
    monkeypatch.setattr(adm, "own_parts", spy)
    await chat.press(AdminSelfCB(action="add"))
    await chat.say("iPad")
    admin = services.admin_client()
    assert [d.name for d in services.db.list_devices(admin.id)] == ["iPad"]
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.add", f"profile:{admin.id}", "ok")]
    await chat.press(Menu(action="devices"))
    assert lists == [admin.id]


async def test_a_gateway_device_opens_the_slot_card_of_the_old_layer_and_remembers_my_devices(services, world):
    chat, _device, built = world
    admin = services.admin_client()
    pi = services.add_device(admin.id, "NASPi").device_id
    services.db.gateway_add(pi, "awglink", 443, "10.99.99.0/30", slot_id=1)
    common.card_from_main(ADMIN, True)
    await chat.press(DeviceCB(action="open", device_id=pi))
    assert built == [(f"telegram:{ADMIN}", pi)]
    assert common.card_is_from_devices(ADMIN), "карточка слота не помнит «📱 Мои устройства»"
    edits = [c for c in chat.calls if c.head.startswith(("+ send", "= edit")) and c.markup is not None]
    assert edits, "карточка слота не пришла"
    assert not [c.toast for c in chat.calls if c.toast]
