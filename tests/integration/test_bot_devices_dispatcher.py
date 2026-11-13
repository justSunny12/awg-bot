"""«📱 Устройства» через диспетчер роли над настоящим агентом (как в сборке процесса): охрана входа,
мост реестра экранов и действие из чата в журнале агента.

- переименование из чата — действие агента от `telegram:<номер>`, в журнале действий — с
  целью-устройством;
- экран после ввода (возврат к карточке) реестр собирает над агентом: мост видит клиента агента и
  ответ «кто я», которые охрана входа дописала в данные события после него;
- переход на главную после ввода, когда устройства уже нет, — прежний экран через мост, живое меню
  одно.

Цена ошибки: мост, который не видит данных охраны, молча рисует карточку прежним слоем — экран
тот же, но обработчик снова держит прежний слой живым; действие мимо журнала — кто что сделал, не
найти.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.screens import devices as dv
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

UID = 5170


def _journal(services) -> list[tuple[str, str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def chat_of(services, make_active_client):
    client = make_active_client(name="Вера", tg_id=UID)
    device = services.add_device(client.id, "Старое").device_id
    return Chat(dispatcher_of("client", services), UID), device


async def test_rename_from_the_chat_is_journaled_and_the_card_after_it_is_built_over_the_agent(
        services, chat_of, monkeypatch):
    chat, device = chat_of
    built: list[tuple[str, int]] = []
    real = dv.card_screen

    async def spy(agent, who, number):
        built.append((str(who.actor), int(number)))
        return await real(agent, who, number)
    monkeypatch.setattr(dv, "card_screen", spy)
    await chat.press(DeviceCB(action="edit_name", device_id=device))
    await chat.say("Новое")
    assert services.db.get_device(device).name == "Новое"
    assert built == [(f"telegram:{UID}", device)], "карточку после ввода собрал прежний слой"
    assert _journal(services) == [(f"telegram:{UID}", "devices.rename", f"device:{device}", "ok")]


async def test_a_device_gone_before_the_input_leads_to_the_main_screen_through_the_bridge(services, chat_of):
    chat, device = chat_of
    await chat.press(DeviceCB(action="edit_name", device_id=device))
    services.remove_device(device)
    await chat.say("Новое")
    sent = [c for c in chat.calls if c.head.startswith("+ send")]
    assert sent and sent[-1].markup is not None, "главная после ввода не пришла"
    assert services.db.get_nav_message_id(UID) is not None
    assert _journal(services) == []
