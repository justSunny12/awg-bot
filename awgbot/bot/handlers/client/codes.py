"""codes.py — часть пакета client (см. __init__): код от человека в чате — приглашение профиля и код
передачи устройства — одним действием агента `identity.claim` от `telegram:<номер>` под ключом события.

До предъявления бот спрашивает агента «кто я»: уже пользователь — «уже есть доступ», администратор с
кодом передачи — «принимать незачем»; у держателя — что он держит и от кого (bot/screens/claim). После
удачного предъявления запись охраны входа об этом аккаунте забывается до ответа: роль сменилась, и
следующее его событие спросит агента заново; «кто я» — тоже заново, экраны — новой роли.

Что после записи сводится вне базы (наборы доступа через шлюзы), сводит агент. Уведомления людям —
администратору, владельцу устройства, дарителю — бот шлёт сам, как прежде; занятые места дарителя —
у прежнего слоя (bot/screens/claimbridge): профиль дарителя новому владельцу агент не читает.
Обработчики команд, которые сюда ведут, — в main.py: они стоят раньше обработчиков ввода.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram.types import Message
from awgbot.bot import keyboards as kb
from awgbot.bot import middleware, texts
from awgbot.bot.handlers.common import purge_menus, send_menu
from awgbot.bot.notifier import notify_one
from awgbot.bot.screens import bridge, claimbridge
from awgbot.bot.screens import claim as cl
from awgbot.common import codeform, config, settings
from awgbot.proto.errors import ApiError
from .home import show_main

LABEL_MAX: Final = 128           # подпись привязки — не длиннее договора идентичности
_HOLDER: Final = frozenset({"own_device", "other_donor"})


def _label(message: Message) -> str:
    """Как человек назвался у поставщика: имя профиля-держателя, если код передачи его заведёт."""
    u = message.from_user
    return (u.first_name or u.username or "")[:LABEL_MAX]


def _handle(message: Message) -> str:
    u = message.from_user
    return f"@{u.username}" if u.username else (u.full_name or str(u.id))


def _activation_notices() -> bool:
    return settings.get_bool("notifications.client_events.activation", True)


async def notify_owner(message: Message, found: cl.Target) -> None:
    """Владельцу устройства — что друг принял приглашение."""
    u = message.from_user
    who = texts.tg_link(u.full_name or u.username or str(u.id), u.id, u.username or "")
    if found.owner.tg_id:
        await notify_one(message.bot, found.owner.tg_id, texts.friend_activated_host_notice(found.device.name, who))


# ── незнакомец ───────────────────────────────────────────────────────────────

async def profile_stranger(message: Message, agent: Any, store: Any, code: str) -> None:
    """Приглашение от незнакомца: доступ открыт — сразу выбор устройства для гайда; администратору —
    уведомление."""
    who = await agent.access.whoami()
    if who.profile is not None:
        await message.answer(texts.ACTIVATION_ALREADY)
        return
    if codeform.purpose_of(code) != "profile":
        await message.answer(texts.ACTIVATION_INVALID)       # код передачи устройства — не приглашение
        return
    try:
        got = await agent.identity.claim(code)
    except ApiError as e:
        if not cl.told(e):
            raise
        await message.answer(cl.said(e, frozenset({"has_access"})))
        return
    middleware.forget(message.from_user.id)
    # одно сообщение: «доступ открыт» и сразу выбор устройства для гайда
    await send_menu(message, store, texts.ACTIVATION_OK_HELP, kb.help_menu(is_initial=True))
    if _activation_notices():
        profile = await agent.users.get(int(got.target))
        await notify_one(message.bot, config.ADMIN_ID,
                         texts.activated_admin_notice(profile, _handle(message), bridge.bot_username()))


async def holder_stranger(message: Message, agent: Any, store: Any, code: str) -> None:
    """Код передачи от незнакомца: заводится профиль-держатель с именем из Telegram."""
    if codeform.purpose_of(code) != "holder":
        await message.answer(texts.ACTIVATION_INVALID)
        return
    who = await agent.access.whoami()
    if "admin" in who.roles:
        await message.answer(texts.FRIEND_ALREADY_USER)
        return
    try:
        got = await agent.identity.claim(code, _label(message))
    except ApiError as e:
        if not cl.told(e):
            raise
        await message.answer(cl.said(e, frozenset({"admin"})))
        return
    middleware.forget(message.from_user.id)
    found = await cl.target(agent, int(got.target))
    # одно сообщение: «тебе передали» и сразу выбор устройства для гайда, как у
    # пользователя; «✅ Настрою сам» — на главную гостя
    await purge_menus(message.bot, store, message.chat.id)
    await send_menu(message, store, texts.friend_activated(found.device.name), kb.help_menu(is_initial=True, guest=True))
    await notify_owner(message, found)


# ── у кого уже есть профиль: гость или пользователь ─────────────────────────

async def holder_member(message: Message, agent: Any, store: Any, code: str) -> None:
    """Ещё одно устройство от того же владельца; иной владелец — отказ, код цел."""
    if codeform.purpose_of(code) != "holder":
        await message.answer(texts.ACTIVATION_INVALID)
        return
    try:
        got = await agent.identity.claim(code, _label(message))
    except ApiError as e:
        if not cl.told(e):
            raise
        extra: dict[str, object] = {}
        if e.data.get("why") == "other_donor":
            mine = await cl.held(agent, await agent.access.whoami())
            extra = {"held": mine.devices, "donor": mine.donor}
        await message.answer(cl.said(e, _HOLDER, extra))
        return
    middleware.forget(message.from_user.id)
    who = await agent.access.whoami()
    found = await cl.target(agent, int(got.target))
    guest = who.profile is None
    await message.answer(texts.friend_device_added(found.device, found.owner, len(who.held), guest=guest))
    if guest:
        await bridge.show_main(message, store, "invited")
    else:
        await show_main(message, agent, who, store)
    await notify_owner(message, found)


async def profile_member(message: Message, agent: Any, store: Any, code: str) -> None:
    """Приглашение у пользователя — «уже есть доступ»; у гостя — переход во владельцы с переносом всех
    переданных устройств (что переедет и от кого — читается до предъявления)."""
    who = await agent.access.whoami()
    if who.profile is not None:
        await message.answer(texts.ACTIVATION_ALREADY)
        await show_main(message, agent, who, store)
        return
    if codeform.purpose_of(code) != "profile":
        await message.answer(texts.ACTIVATION_INVALID)
        return
    moved = await cl.held(agent, who)
    try:
        got = await agent.identity.claim(code)
    except ApiError as e:
        if not cl.told(e):
            raise
        await message.answer(cl.said(e))
        return
    middleware.forget(message.from_user.id)
    fresh = await agent.access.whoami()
    new = await agent.users.get(int(got.target))
    bot_name = bridge.bot_username()
    notice = texts.activated_admin_notice(new, _handle(message), bot_name)
    if moved.devices:
        donor = moved.donor
        await message.answer(texts.guest_upgraded(donor, moved.devices, new.device_limit))
        if donor is not None and donor.tg_id:
            quota = await claimbridge.donor_quota(donor.id)
            if quota is not None:
                owner = (await cl.target(agent, moved.devices[0].id)).owner
                await notify_one(message.bot, donor.tg_id,
                                 texts.guest_upgraded_donor_notice(moved.devices, owner, *quota))
        notice += texts.guest_upgraded_admin_tail(donor, moved.devices, new.device_limit, bot_name)
    else:
        await message.answer(texts.ACTIVATION_OK)
    await show_main(message, agent, fresh, store)
    if _activation_notices():
        await notify_one(message.bot, config.ADMIN_ID, notice)


__all__ = ["holder_member", "holder_stranger", "notify_owner", "profile_member", "profile_stranger"]
