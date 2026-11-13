"""peeradmin.py — роль админа второго сервера: роутер роли, экран Т-РН1 прежней сборкой (вне события
и для итога ввода кода в peercode.py) и «👤 Меню пользователя». Ни одного обработчика, пишущего в
данные этого сервера: роль — только чтение сведений о паре; ввод аварийного кода, пока открыто окно
кода, — в peercode.py (его роутер стоит перед этим). Роутер — только под RoleFilter("peer_admin").

/start, любой текст и «🔄 Обновить» — над клиентом агента (peerscreen, регистрация — импортом ниже, на
прежнем месте). «👤 Меню пользователя» остаётся здесь: профиль прежнего вида, отметка хранилища бота о
сессии пользователя (её читает охрана входа) и главная пользователя у реестра экранов — прежним путём.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot.callbacks import PeerCB
from awgbot.bot.handlers.common import call
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.handlers.peerroutes import role as router
from awgbot.bot.handlers.peerscreen import any_text, refresh, start  # noqa: F401 — регистрация раньше «👤 Меню пользователя»
from awgbot.bot.texts.reserve import peeradmin as pt


async def _screen(services, role: str = "peer_admin"):
    d = await call(services.reserve_peer_admin_summary)
    return pt.screen(d), rkb.peer_admin(code_needed=bool(d.get("code_needed")), has_client=bool(d.get("has_client")),
                                        in_card=(role == "admin"))


@router.callback_query(PeerCB.filter(F.action == "client"))
async def as_client(cb: CallbackQuery, services, **_):
    """«👤 Меню пользователя»: он ещё и пользователь этого сервера — на время сессии
    middleware ведёт его как пользователя; экран роли вернётся сам через полчаса."""
    from awgbot.bot import screens, store
    from awgbot.bot.handlers.common import send_menu
    uid = int(cb.from_user.id)
    client = await call(services.reserve_peer_admin_client)
    if client is None or int(getattr(client, "tg_id", 0) or 0) != uid:
        await cb.answer("Ты не пользователь этого сервера", show_alert=True)
        return
    marks = store.of(services)                            # срок сессии — отметка хранилища бота
    marks.peer_menu_on(uid)
    parts = await screens.render("main", services=services, role="client", client=client, chat_id=cb.message.chat.id)
    await cb.answer()
    if parts is None:
        marks.peer_menu_off(uid)
        return
    await send_menu(cb.message, services, parts[0], parts[1])
