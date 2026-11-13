"""blockmenu.py — роутер ручных блокировок администратора (см. handlers/admin/blocks.py) и его первый
экран — «🔒 Блокировка …» с тумблерами — над клиентом агента.

Чтения — пачкой (bot/screens/profiles): профиль — одна пачка; устройство — устройство, затем профиль
его владельца (его номера до первой не знать). Профиля или устройства нет, нажал не администратор —
для экрана одно, «нет», как прежде. Сама блокировка и снятие (с уведомлениями) — прежний слой,
blocks.py: его обработчики регистрируются на этом же роутере следом.
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.handlers.common import edit
from awgbot.bot.screens import profiles as pf

router = Router(name="admin.blocks")


@router.callback_query(BlockCB.filter(F.action == "menu_block"))
async def admin_block_menu(cb: CallbackQuery, callback_data: BlockCB, agent):
    """Экран блокировки; первое открытие (kind пуст) — тумблеры по умолчанию:
    пауза и уведомление включены; нажатие тумблера приходит сюда же с новым
    состоянием в kind и days."""
    first = not callback_data.kind
    notify = True if first else callback_data.kind == "notified"
    if callback_data.target == "cli":
        found = await pf.profile(agent, callback_data.ref)
        if found is None:
            await cb.answer(ui.Toast.no_profile, show_alert=True)
            return
        pause = (True if first else callback_data.days >= 0) if found.period_end else None
        await edit(cb, texts.block_client_ask(found, await pf.bot_name(cb.bot), pause=bool(pause)),
                   kb.block_kb("cli", found.id, pause=pause, notify=notify))
    else:
        got = await pf.device_owner(agent, callback_data.ref)
        if got is None:
            await cb.answer(ui.Toast.no_device, show_alert=True)
            return
        dev, owner = got
        await edit(cb, texts.block_device_ask_admin(dev.name, owner, await pf.bot_name(cb.bot)),
                   kb.block_kb("dev", dev.id, pause=None, notify=notify))
    await cb.answer()


__all__ = ["admin_block_menu", "router"]
