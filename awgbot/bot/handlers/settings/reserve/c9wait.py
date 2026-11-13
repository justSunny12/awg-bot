"""c9wait.py — экран «не ждать» (ссылка «не ждать?» в плашке С9 карточки резерва,
/start rsv-c9) над клиентом агента: подтверждение и «🗑 Не ждать» — снятие отметки действием
модуля резерва (итог — событием тела); отметка уже снята — всплывашка и карточка. Вне события
экран рисует прежняя сборка (movebridge.c9_screen)."""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot.callbacks import RsvCB
from awgbot.bot.handlers.common import edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs, rsvmove as rm
from awgbot.bot.texts.reserve import c9wait as ct
from awgbot.proto.errors import ApiError

from .._router import router

GONE_TOAST = "Ожидание уже отключено — синхронизация не выполняется"


async def c9_screen(agent):
    """(text, markup) экрана «не ждать»; отметки нет — пояснение и только «Назад»."""
    v = await agent.reserve.c9_wait()
    return ct.screen_text(rm.c9_dict(v.mark), v.name), rkb.c9_wait(can_drop=v.mark is not None)


@router.callback_query(RsvCB.filter(F.action == "c9_drop"))
async def c9_drop(cb: CallbackQuery, agent):
    try:
        dropped = await agent.reserve.c9_drop()
    except ApiError as e:
        toast = rm.refused(e)
        await edit(cb, *await c9_screen(agent))              # что известно о резерве — свежим
        await cb.answer(toast, show_alert=True)
        return
    await edit(cb, *await rs.screen(agent, cb.bot))
    if not dropped:                                           # повторное нажатие или снята фактом
        await cb.answer(GONE_TOAST)
        return
    await cb.answer("Ожидание изменений сброшено")
