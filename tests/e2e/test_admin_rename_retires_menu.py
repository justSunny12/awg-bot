"""Администратор переименовывает своё устройство, нажав «✏️ Имя» не на живом меню: прежнее меню гаснет.

Цепочка — как в чате: `/start` (главная — живое меню), «📱 Мои устройства» и карточка на ней же, а
«✏️ Имя» нажато на другом сообщении (прежняя карточка, оставшаяся в чате с кнопками). Приглашение
встаёт на месте нажатого сообщения; после ввода имени приглашение и ввод удаляются, итог приходит
новым сообщением — и оно одно несёт кнопки: у главной, которая оставалась живым меню, клавиатура
снимается.

Цена ошибки: главная, собранная над клиентом агента, не записана живым меню — после итога в чате
два сообщения с кнопками, и нажатие на верхнем правит экран, которого человек уже не видит.
"""
from __future__ import annotations

import pytest

from awgbot.bot import store as botstore
from awgbot.common import config
from tests import botagent, botkit

pytestmark = pytest.mark.e2e


def _button(chat, part: str) -> str:
    for call in reversed(chat.calls):
        rows = getattr(call.markup, "inline_keyboard", None) or []
        for b in (b for row in rows for b in row):
            if part in b.text:
                return b.callback_data or ""
    raise AssertionError(f"кнопки с «{part}» в чате нет")


async def test_the_main_screen_is_retired_when_the_name_was_asked_on_another_message(services, fake_awg):
    services.ensure_admin_client()
    admin = services.db.get_client_by_tg(config.ADMIN_ID)
    services.add_device(admin.id, "Админ")
    chat = botkit.Chat(botagent.dispatcher_of("client", services), config.ADMIN_ID)
    store = botstore.of(services)

    await chat.say("/start")
    main = chat.session.nav
    assert store.get_nav_message_id(chat.uid) == main, "главная администратора не записана живым меню"
    await chat.press(_button(chat, "Мои устройства"))
    await chat.press(_button(chat, "Админ"))
    assert store.get_nav_message_id(chat.uid) == main

    other = 2                                              # сообщение с кнопками выше по чату
    chat.session.messages[(chat.session.chat_id, other)] = {"text": "прежняя карточка"}
    chat.session.nav = other
    await chat.press(_button(chat, "Имя"))
    assert store.get_nav_message_id(chat.uid) == main, "приглашение на чужом сообщении перевело живое меню"

    before = len(chat.calls)
    await chat.say("Ноутбук")
    heads = [c.head for c in chat.calls[before:]]
    assert f"- delete #{other}" in heads, heads
    off = heads.index(f"- markup off #{main}")
    sent = next(i for i, h in enumerate(heads) if h.startswith("+ send"))
    assert off < sent, f"клавиатура главной снята после итога или не снята: {heads}"
    assert store.get_nav_message_id(chat.uid) == chat.session.nav != main, "итог не стал живым меню"
    assert services.db.list_devices(admin.id)[0].name == "Ноутбук"
