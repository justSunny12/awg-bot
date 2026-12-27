"""help.py — «❓ Как подключить»: выбор платформы — место под главной. Из живого меню («создано», главная гостя)
открывается на его месте; из-под выданного ключа — новым сообщением ниже: ключ, без кнопок, остаётся над гайдом, пока
человек из него не выйдет; из уведомления — тоже ниже, уведомление остаётся как есть. Открытый у устройства помнит
его и вид выданного кода в своих кнопках (`keyboards/guide/route`). «✅ Настрою сам» приветствия после
активации — главная на месте приветствия."""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import media, screens, show
from awgbot.bot.callbacks import FriendCB, GuideCB, HelpCB
from awgbot.bot.handlers import home
from awgbot.bot.keyboards import bar
from awgbot.bot.keyboards.guide import help as kb
from awgbot.bot.keyboards.guide import route
from awgbot.bot.store import Db, nav
from awgbot.render.guide import help as words


def parts(role: str, device: int = 0, kind: str = "") -> screens.Parts:
    under = bar.bar(role, "home", gateways=False, at_root=False)
    assert under is not None                               # раздел — у пользователя и гостя, панель есть у обоих
    return words.page(bar.steps(role), kb.rows(device, kind)), under


async def _open(cb: CallbackQuery, db: Db, shown: screens.Parts) -> None:
    """На месте живого меню или новым меню внизу."""
    bot, place, mid = show.origin(cb)
    if await db.run(nav.live, place) == mid:
        await media.screen(cb, db, *shown, same=True)
    else:
        await show.send_menu_to(bot, db, place, *shown)
    await cb.answer()


async def on_help(cb: CallbackQuery, state: FSMContext, db: Db, role: str = "", **_: Any) -> None:
    """Выбор платформы без устройства; прежний диалог закрыт."""
    await state.clear()
    await _open(cb, db, parts(role))


async def on_device(cb: CallbackQuery, callback_data: GuideCB, state: FSMContext, db: Db, role: str = "",
                    **_: Any) -> None:
    """Выбор платформы у известного устройства. Из-под ключа (вид выдачи назван) — ниже: у ключа кнопки сняты, на учёте
    выданного он остаётся."""
    await state.clear()
    shown = parts(role, callback_data.dev, callback_data.kind)
    if not callback_data.kind:
        await _open(cb, db, shown)
        return
    bot, place, mid = show.origin(cb)
    await show.send_menu_to(bot, db, place, *shown, keep=mid, same=True)
    await show.dim(bot, place.chat, mid)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="guide.help")
    router.callback_query(HelpCB.filter(F.platform == "root"))(on_help)
    router.callback_query(GuideCB.filter((F.guide == route.ROOT) & (F.dev > 0)))(on_device)
    router.callback_query(FriendCB.filter(F.action == "help"))(on_help)
    router.callback_query(HelpCB.filter(F.platform == "skip"))(home.on_menu_main)
    return router


__all__ = ["make_router", "on_device", "on_help"]
