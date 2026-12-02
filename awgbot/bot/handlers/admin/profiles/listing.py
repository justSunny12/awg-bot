"""listing.py — список профилей администратора («👥 Профили»): число, «онлайн N» и кнопка на профиль со значком
состояния; страница списка — `paging`.

Отбор показа — свой: `users.list` отдаёт и держателей, и профиль администратора первым, а список прежней версии —
только владельцы без администратора (его устройства и доступ — на главной). Чего бот не решает: кто «на связи» —
опорный момент опроса (`traffic.online`), истекла ли подписка — `Sub.status` (агент называет истёкшей и подписку,
конец которой прошёл до такта сроков), закрыт ли профиль и чем — `blocks.profiles`.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import ProfileClosure
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Online
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import paging, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.keyboards.profiles import listing as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.profiles import listing as words

SCREEN: Final = "clients"            # имя списка у `paging` и кнопок листания
PAGE: Final = 200                    # страница `users.list`: наибольшая, что принимает договор


async def _owners(link: Link) -> list[Profile]:
    """Владельцы без профиля администратора, в порядке списка агента; страницы — по очереди, курсором ответа."""
    users = link.of(users_api.Api, "users")
    out: list[Profile] = []
    after = 0
    while True:
        page = await users.list("name", after, PAGE)
        out += [p for p in page.items if p.kind == "owner" and not p.admin]
        if page.next is None:
            return out
        after = int(page.next)


async def parts(link: Link, chat: int) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) списка профилей на запомненной странице чата."""
    owners = await _owners(link)
    got = await link.batch(link.of(traffic_api.Api, "traffic").online.call(),
                           link.of(blocks_api.Api, "blocks").profiles.call(),
                           link.of(subscription_api.Api, "subscription").list.call())
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    online_rows: list[Online] = got[0]
    closures: list[ProfileClosure] = got[1]
    subs: list[Sub] = got[2]
    online = {int(o.profile) for o in online_rows if o.profile is not None}
    closed = {int(c.profile): frozenset(c.reasons) for c in closures}
    expired = {int(s.profile) for s in subs if s.status == "expired"}
    rows = [(int(p.id), words.entry(words.state_icon(reasons=closed.get(int(p.id), frozenset()),
                                                     expired=int(p.id) in expired, pending=p.state == "pending",
                                                     online=int(p.id) in online), p.name))
            for p in owners]
    text = words.header(len(owners), sum(1 for p in owners if int(p.id) in online))
    return text, kb.admin_clients(rows, paging.page_of(chat, SCREEN))


async def on_list(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, **_: Any) -> None:
    """«👥 Профили»: диалог сброшен, список на месте сообщения под кнопкой."""
    await state.clear()
    await cb.answer()
    chat = show.origin(cb)[1]
    await show.edit(cb, db, *await parts(link, chat))


def make_router() -> Router:
    router = Router(name="admin.profiles.listing")
    router.callback_query(Menu.filter(F.action == "clients"))(on_list)
    return router


__all__ = ["PAGE", "SCREEN", "make_router", "on_list", "parts"]
