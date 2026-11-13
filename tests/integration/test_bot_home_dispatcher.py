"""Главная, «💳 Подписка», пауза и добавление устройства через диспетчер роли над настоящим агентом (как в
сборке процесса): охрана входа, мост реестра экранов и действие из чата в журнале агента.

- /start и «В меню» рисуют главную над агентом от `telegram:<номер>`; ссылка `/start sub` — «💳 Подписка»
  над агентом через реестр экранов;
- новое устройство из чата — действие агента от `telegram:<номер>`, в журнале — с целью-профилем;
- пауза ставится прежним слоем (держателям он говорит сам), а экран подписки после неё собирается над
  агентом.

Цена ошибки: экран, который молча собирается прежним слоем, держит его живым там, где его уже не ищут;
действие мимо журнала — кто что сделал, не найти.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import DeviceCB, Menu, PauseCB
from awgbot.bot.screens import home
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

UID = 5270


def _journal(services) -> list[tuple[str, str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def world(services, make_active_client):
    client = make_active_client(name="Вера", tg_id=UID, period_kind="year", device_limit=3)
    return Chat(dispatcher_of("client", services), UID), client


def _spy(monkeypatch, name: str) -> list[str]:
    built: list[str] = []
    real = getattr(home, name)

    async def spy(agent, who):
        built.append(str(who.actor))
        return await real(agent, who)
    monkeypatch.setattr(home, name, spy)
    return built


async def test_start_and_back_to_menu_draw_the_main_screen_over_the_agent(services, world, monkeypatch):
    chat, _client = world
    built = _spy(monkeypatch, "main_parts")
    await chat.say("/start")
    await chat.press(Menu(action="main"))
    assert built == [f"telegram:{UID}"] * 2, "главную собрал прежний слой"
    assert services.db.get_nav_message_id(UID) is not None
    assert _journal(services) == []


async def test_the_subscription_link_goes_through_the_registry_over_the_agent(services, world, monkeypatch):
    chat, _client = world
    built = _spy(monkeypatch, "sub_parts")
    await chat.say("/start sub")
    assert built == [f"telegram:{UID}"], "«💳 Подписка» по ссылке собрал прежний слой"


async def test_a_new_device_from_the_chat_is_journaled(services, world):
    chat, client = world
    await chat.press(DeviceCB(action="add"))
    await chat.say("Планшет")
    assert [d.name for d in services.db.list_devices(client.id)] == ["Планшет"]
    assert _journal(services) == [(f"telegram:{UID}", "devices.add", f"profile:{client.id}", "ok")]


async def test_the_pause_is_set_by_the_old_layer_and_the_screen_after_it_over_the_agent(
        services, world, monkeypatch):
    chat, client = world
    built = _spy(monkeypatch, "sub_screen")
    await chat.press(PauseCB(action="pick", ref=client.id, days=7))
    fresh = services.db.get_client(client.id)
    assert fresh.is_paused and int(fresh.pause_reserved_days) == 7
    assert built == [f"telegram:{UID}"], "экран подписки после паузы собрал прежний слой"
