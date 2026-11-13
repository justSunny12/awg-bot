"""unpairing.py — «🗑 Удалить резерв» (Т-Р13) над клиентом агента: вопрос с последствиями (РФ-доступ
через второй сервер, настройка DNS-записи) и удаление — действием модуля резерва (слово второму
серверу, снятие у себя, канал пары прочь). Регистрируются импортом из card.py на прежнем месте
роутера настроек.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.texts.reserve import notices, section as st_t
from awgbot.proto.errors import ApiError

from .._router import router


@router.callback_query(RsvCB.filter(F.action == "unpair"))
async def unpair_ask(cb: CallbackQuery, agent):
    t = await agent.reserve.toggles()
    if t.unpair_why:
        await cb.answer(ui.toast_cap(t.unpair_why), show_alert=True)
        return
    rf: dict[str, object] = {}
    if t.rf_use:
        rf["use"] = True
    if t.rf_peer_use is not None:
        rf["peer_use"] = {"since": t.rf_peer_use}
    await edit(cb, st_t.unpair_dialog(t.peer, rf, dns=t.dns_set), rkb.confirm_unpair())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "unpair_yes"))
async def unpair_yes(cb: CallbackQuery, agent):
    try:
        name = await agent.reserve.unpair()
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await edit(cb, *await rs.screen(agent, cb.bot))
    await cb.message.answer(notices.unpaired(name or "резерв"))
    await cb.answer("Резерв удалён")


__all__ = ["unpair_ask", "unpair_yes"]
