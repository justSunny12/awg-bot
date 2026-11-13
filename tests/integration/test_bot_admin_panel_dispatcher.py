"""Главная администратора и экраны за её счётчиками через диспетчер роли над настоящим агентом (как в
сборке процесса): шапка — пачкой агента от `telegram:<номер>`, прежний снимок главной не зовётся;
«📶 Онлайн», «🟡 Истекают», «📊 Трафик» — и нажатием, и ссылкой `/start` — собираются над агентом;
чтения шапки и списков пользователю закрыты политикой агента.

Цена ошибки: экран, тихо собранный прежним слоем, байт в байт тот же — снимки этого не видят, а
обработчик держит прежний слой живым; чтение, открытое пользователю, — он видит чужой трафик и кто на
связи.
"""
from __future__ import annotations

import pytest

from awgbot.bot.agent import scope
from awgbot.bot.callbacks import Menu
from awgbot.bot.screens import counters as ct
from awgbot.bot.screens import panel as pn
from awgbot.common import config
from awgbot.proto.errors import ApiError
from tests.botagent import client_of, dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

UID = 5171


def _boom(*_a, **_k):
    raise AssertionError("экран собран прежним слоем")


@pytest.fixture()
def admin_chat(services):
    services.ensure_admin_client()
    return Chat(dispatcher_of("client", services), int(config.ADMIN_ID))


async def test_the_main_screen_is_read_over_the_agent_from_the_presser(services, admin_chat, monkeypatch):
    actors: list[str] = []
    real = pn.read

    async def spy(agent):
        from awgbot.bot.agent import ids
        actors.append(str(ids.actor()))
        return await real(agent)
    monkeypatch.setattr(pn, "read", spy)
    monkeypatch.setattr(services, "admin_panel_snapshot", _boom)
    await admin_chat.say("/start")
    assert actors == [f"telegram:{config.ADMIN_ID}"]
    assert [c for c in admin_chat.calls if c.head.startswith("+ send") and c.markup is not None], "главной нет"


@pytest.mark.parametrize("action, old", [("online", "online_devices"), ("expiring", "expiring_subscriptions"),
                                         ("traffic", "traffic_by_profile")])
async def test_the_counter_screens_are_built_over_the_agent(services, admin_chat, monkeypatch, action, old):
    monkeypatch.setattr(services, old, _boom)
    await admin_chat.press(Menu(action=action).pack())
    await admin_chat.say(f"/start {action}")
    drawn = [c for c in admin_chat.calls if c.head.startswith(("+ send", "= edit")) and c.markup is not None]
    assert len(drawn) >= 2, [c.head for c in admin_chat.calls]


async def test_the_link_screen_goes_through_the_counter_builder(services, admin_chat, monkeypatch):
    seen: list[int] = []
    real = ct.online_screen

    async def spy(agent, who, chat_id, bot_username):
        seen.append(chat_id)
        return await real(agent, who, chat_id, bot_username)
    monkeypatch.setattr(ct, "online_screen", spy)
    await admin_chat.say("/start online")
    assert seen == [int(config.ADMIN_ID)]


@pytest.mark.parametrize("op", ["traffic.online", "traffic.months", "health.shown", "updates.available",
                                "users.service"])
async def test_the_panel_reads_are_closed_to_a_user(services, make_active_client, op):
    make_active_client(name="Вера", tg_id=UID)
    agent = client_of(services)
    module, name = op.split(".")
    with scope(f"telegram:{UID}", None):
        with pytest.raises(ApiError) as e:
            await getattr(getattr(agent, module), name)()
    assert e.value.name == "denied"
