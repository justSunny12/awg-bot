"""delete.py — удаление профиля у администратора: подтверждение с последствиями и само удаление.

Подтверждение называет, сколько устройств уйдёт вместе с профилем и кто из держателей потеряет переданное. Можно
ли удалить — решает агент (профиль администратора и служебный — `failed{service}`), бот лишь переводит отказ в
слова. Удаление не одной транзакцией: устройство, которое AWG не снял, остаётся, и с ним — профиль (`done` нет);
тогда экран называет оставшиеся устройства и предлагает повторить. Их имена — из чтения до действия, одной пачкой с
профилем: после действия обработчик агента не читает — отказ такого чтения сказал бы «не выполнено» о частично
выполненном. Удалён — нажатое становится следом без кнопок, список профилей — новым сообщением. Держателям снятых
устройств говорит агент — и при частичном удалении.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.types import CallbackQuery

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Lent
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Removed
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import SERVICE, Profile
from awgbot.bot import reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common, listing
from awgbot.bot.keyboards.profiles import delete as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.profiles import delete as words
from awgbot.render.textfmt.atoms import toast_cap

WORDS: Final = {**common.GONE, SERVICE: words.ADMIN_UNDELETABLE}


def _lent(x: Lent) -> words.Lent:
    """Держатель переданного устройства: подпись и аккаунт его Telegram, пока их нет — имя профиля."""
    b = reads.telegram_of(x.holder.bindings)
    if b is not None:
        return b.label or x.holder.name, int(b.subject), b.handle or "", x.device.name
    return x.holder.name, 0, "", x.device.name


async def on_delete(cb: CallbackQuery, callback_data: ClientCB, db: Db, link: Link, **_: Any) -> None:
    n = callback_data.client_id
    try:
        p = await common.profile(link, n)
        devices = await common.devices_all(link, n)
        lent: list[Lent] = await link.of(devices_api.Api, "devices").lent(n)
    except RemoteError as e:
        await common.refused(cb, e, common.GONE)
        return
    await show.edit(cb, db, words.delete_ask(p.name, len(devices), [_lent(x) for x in lent]),
                    kb.client_delete_confirm(n))
    await cb.answer()


async def on_delete_yes(cb: CallbackQuery, callback_data: ClientCB, db: Db, link: Link, **data: Any) -> None:
    n = callback_data.client_id
    try:
        got = common.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(n),
                                               link.of(devices_api.Api, "devices").list.call(n, 0, common.PAGE)))
        p: Profile = got[0]
        devices = await common.devices_all(link, n, got[1])
        removed: Removed = await link.of(people_api.Api, "people").remove(n)
    except RemoteError as e:
        await common.refused(cb, e, WORDS)
        return
    if not removed.done:
        kept = {int(d) for d in removed.kept}
        left = [d.name for d in devices if int(d.id) in kept]
        await show.edit(cb, db, words.delete_partial(p.name, left), kb.client_delete_retry(n))
        await cb.answer(toast_cap(words.DELETE_PARTIAL_TOAST), show_alert=True)
        return
    chat = show.origin(cb)[1]
    await show.done_anew(cb, db, words.deleted_note(p.name, len(removed.gone)), lambda: listing.parts(link, chat),
                         data, link=link)


def make_router() -> Router:
    router = Router(name="admin.profiles.delete")
    router.callback_query(ClientCB.filter(F.action == "delete"))(on_delete)
    router.callback_query(ClientCB.filter(F.action == "delete_yes"))(on_delete_yes)
    return router


__all__ = ["make_router"]
