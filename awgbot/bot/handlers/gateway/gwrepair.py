"""gwrepair.py — «🚑 Восстановить» с панели и «🩺 Здоровья» бота шлюза над клиентом агента.

Перезапуски AWG и бота — «🔧 Сервис» общих разделов; здесь — восстановление обвязки шлюза:
подтверждение с ценой (несёт ли шлюз трафик — его знает агент из канала) и действие `gw.repair`.
Снимок с новым состоянием серверу уходит сразу из тела операции (а не тактом монитора). Итог
остаётся в чате отдельным сообщением: «когда и чем кончилось» спрашивают потом, а панель
переписывается следующей навигацией.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import GwCB
from awgbot.bot.handlers.common import edit_nav

from ._router import router
from .home import show_panel


@router.callback_query(GwCB.filter(F.action == "reassert"))
async def gw_confirm(cb: CallbackQuery, callback_data: GwCB, agent, store):
    back = callback_data.val if callback_data.val in ("panel", "health") else "panel"   # откуда пришли — туда и отмена
    link = await agent.gw.link()
    await edit_nav(cb, store, texts.gw_confirm_reassert(link.carries_traffic), kb.gateway_confirm_kb("reassert", back))
    await cb.answer()


@router.callback_query(GwCB.filter(F.action == "reassert!"))
async def gw_execute(cb: CallbackQuery, callback_data: GwCB, agent, store):
    await cb.answer("Восстанавливаю…")
    done = await agent.gw.repair()
    await edit_nav(cb, store, texts.gateway_op_result("Шлюз восстановлен", "Шлюз не восстановлен", done.ok, done.why,
                                                      texts.REASSERT_FAIL_HINT), None)
    await show_panel(cb.message, agent, store, fresh=True, keep_id=cb.message.message_id)


__all__ = ["gw_confirm", "gw_execute"]
