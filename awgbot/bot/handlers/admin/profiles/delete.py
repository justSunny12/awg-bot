"""delete.py — удаление профиля у администратора: подтверждение с последствиями и само удаление.

Подтверждение называет, сколько устройств уйдёт вместе с профилем и кто из держателей потеряет переданное. Можно
ли удалить — решает агент (профиль администратора и служебный — `failed{service}`), бот лишь переводит отказ в
слова. Удаление не одной транзакцией: устройство, которое AWG не снял, остаётся, и с ним — профиль (`done` нет);
тогда экран называет оставшиеся устройства и предлагает повторить. Удалён — нажатое становится следом без кнопок,
список профилей — новым сообщением. Держателям снятых устройств говорит агент — и при частичном удалении.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Lent
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Removed
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, SERVICE, Profile
from awgbot.bot import show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common, listing
from awgbot.bot.keyboards.profiles import create as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.profiles import create as words
from awgbot.render.textfmt.atoms import Toast, toast_cap

PAGE: Final = 200                     # страница `devices.list`: наибольшая, что принимает договор
TELEGRAM: Final = "telegram"
GONE: Final = {NO_PROFILE: Toast.no_profile}
WORDS: Final = {NO_PROFILE: Toast.no_profile, SERVICE: words.ADMIN_UNDELETABLE}


async def _devices(link: Link, profile: int) -> list[Device]:
    """Все устройства владельца — страницами по очереди, курсором ответа."""
    devices = link.of(devices_api.Api, "devices")
    out: list[Device] = []
    after = 0
    while True:
        page = await devices.list(profile, after, PAGE)
        out += page.items
        if page.next is None:
            return out
        after = int(page.next)


def _lent(x: Lent) -> words.Lent:
    """Держатель переданного устройства: подпись и аккаунт его Telegram, пока их нет — имя профиля."""
    for b in x.holder.bindings:
        if b.provider == TELEGRAM:
            return b.label or x.holder.name, int(b.subject), b.handle or "", x.device.name
    return x.holder.name, 0, "", x.device.name


async def on_delete(cb: CallbackQuery, callback_data: ClientCB, db: Db, link: Link, **_: Any) -> None:
    n = callback_data.client_id
    try:
        p: Profile = await link.of(users_api.Api, "users").get(n)
        devices = await _devices(link, n)
        lent: list[Lent] = await link.of(devices_api.Api, "devices").lent(n)
    except RemoteError as e:
        await common.refused(cb, e, GONE)
        return
    await show.edit(cb, db, words.delete_ask(p.name, len(devices), [_lent(x) for x in lent]),
                    kb.client_delete_confirm(n))
    await cb.answer()


async def on_delete_yes(cb: CallbackQuery, callback_data: ClientCB, db: Db, link: Link, **_: Any) -> None:
    n = callback_data.client_id
    try:
        p: Profile = await link.of(users_api.Api, "users").get(n)
        removed: Removed = await link.of(people_api.Api, "people").remove(n)
        kept = set() if removed.done else {int(d) for d in removed.kept}
        left = [d.name for d in await _devices(link, n) if int(d.id) in kept] if kept else []
    except RemoteError as e:
        await common.refused(cb, e, WORDS)
        return
    if not removed.done:
        await show.edit(cb, db, words.delete_partial(p.name, left), kb.client_delete_retry(n))
        await cb.answer(toast_cap(words.DELETE_PARTIAL_TOAST), show_alert=True)
        return
    await cb.answer()
    bot, chat, mid = show.origin(cb)
    await show.edit(cb, db, words.deleted_note(p.name, len(removed.gone)), None)
    parts = await listing.parts(link, chat)
    if isinstance(cb.message, Message):
        await show.send_menu(cb.message, db, *parts, keep=mid)       # след уже без кнопок — второй раз не гасить
    else:
        await show.send_menu_to(bot, db, chat, *parts)


def make_router() -> Router:
    router = Router(name="admin.profiles.delete")
    router.callback_query(ClientCB.filter(F.action == "delete"))(on_delete)
    router.callback_query(ClientCB.filter(F.action == "delete_yes"))(on_delete_yes)
    return router


__all__ = ["make_router"]
