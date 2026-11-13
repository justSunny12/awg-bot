"""Вход по коду через диспетчер роли над настоящим агентом (как в сборке процесса): охрана входа, мост
реестра экранов, предъявление кода из чата в журнале агента.

- незнакомец по приглашению становится пользователем: предъявление — от его аккаунта; следующее его
  событие — уже главная пользователя над агентом;
- незнакомец по коду передачи становится держателем с именем из Telegram; следующее событие —
  главная гостя;
- держатель по приглашению становится владельцем: устройства переехали;
- код администратора сообщением — то же действие агента от приславшего.

Цена ошибки: код, предъявленный мимо агента, — без журнала; после кода человек ещё в прежней роли и
слышит «не узнаю тебя».
"""
from __future__ import annotations

import pytest

from awgbot.bot import texts
from awgbot.bot.screens import home
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

OWNER, UID = 5330, 5331


def _journal(services) -> list[tuple[str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit")) and "→" not in c.head]


async def test_a_stranger_with_an_invite_becomes_a_user_and_his_next_event_is_the_main_screen(
        services, monkeypatch):
    created = services.create_client("Вера", 3, "year", 0)
    built: list[str] = []
    real = home.main_parts

    async def spy(agent, who):
        built.append(str(who.actor))
        return await real(agent, who)
    monkeypatch.setattr(home, "main_parts", spy)
    chat = Chat(dispatcher_of("client", services), UID, name="Вера")
    await chat.say(f"/start {created.invite_code}")
    assert _journal(services) == [(f"telegram:{UID}", "identity.claim", "ok")]
    assert services.db.get_client_by_tg(UID).id == created.client_id
    assert _sent(chat)[-1] == texts.ACTIVATION_OK_HELP
    await chat.say("/start")
    assert built == [f"telegram:{UID}"], "после кода — не главная пользователя над агентом"


async def test_a_stranger_with_a_handover_code_becomes_a_holder_named_from_telegram(services, make_active_client):
    owner = make_active_client(name="Вася", tg_id=OWNER)
    dev = services.add_device(owner.id, "Телефон").device_id
    code = services.make_device_friendly(dev)
    chat = Chat(dispatcher_of("client", services), UID, name="Артём")
    await chat.say(f"/code {code}")
    holder = services.db.get_client(services.db.get_device(dev).holder_client_id)
    assert holder.is_guest and holder.name == "Артём"
    assert _journal(services) == [(f"telegram:{UID}", "identity.claim", "ok")]
    assert _sent(chat)[-1] == texts.friend_activated("Телефон")
    await chat.say("/start")
    assert "Подписка профиля" in _sent(chat)[-1] and "Вася" in _sent(chat)[-1], "после кода — не главная гостя"


async def test_a_holder_with_an_invite_becomes_the_owner_of_what_he_held(services, make_active_client):
    owner = make_active_client(name="Вася", tg_id=OWNER, device_limit=3)
    dev = services.add_device(owner.id, "Телефон").device_id
    assert services.activate_friend(services.make_device_friendly(dev), tg_id=UID, tg_name="Артём").ok
    created = services.create_client("Артём", 2, "year", 0)
    chat = Chat(dispatcher_of("client", services), UID, name="Артём")
    await chat.say(f"/code {created.invite_code}")
    assert services.db.get_device(dev).client_id == created.client_id
    assert _journal(services)[-1] == (f"telegram:{UID}", "identity.claim", "ok")
    assert any(t.startswith(texts.ACTIVATION_OK) and "Телефон" in t for t in _sent(chat))


async def test_an_admin_code_message_is_the_same_claim_of_the_sender(services):
    services.ensure_admin_client()
    code = services.agent.identity.admin_code("add").code
    chat = Chat(dispatcher_of("client", services), UID, name="Анна")
    await chat.say(code)
    assert _journal(services)[-1] == (f"telegram:{UID}", "identity.claim", "ok")
    assert UID in services.admin_accounts()
