"""toggles.py — тумблеры карточки «🛟 Резерв» над клиентом агента: «Готов быть резервом» (выключение
при паре — через диалог Т-Р14), «Шлюзы для резерва» (выключение в эпизоде — через диалог Т-РТ4) и
рычаг возврата (Т-Р15).

Что спросить до действия — одно чтение `reserve.toggles`; запись и всё вокруг (пакеты гостевой зоны,
слово второму серверу, согласие сразу) — действием модуля резерва от нажавшего. Регистрируются
импортом из card.py на прежнем месте роутера настроек.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.texts.reserve import section as st_t
from awgbot.proto.errors import ApiError

from .._router import router


async def _section(cb: CallbackQuery, agent) -> None:
    await edit(cb, *await rs.screen(agent, cb.bot))


async def _refused(cb: CallbackQuery, e: ApiError) -> None:
    if not spoken(e):
        raise e
    await cb.answer(ui.toast_cap(e), show_alert=True)


@router.callback_query(RsvCB.filter(F.action == "ready"))
async def ready_toggle(cb: CallbackQuery, agent, state: FSMContext):
    t = await agent.reserve.toggles()
    if t.ready and t.paired:
        await edit(cb, st_t.ready_off_dialog(t.peer), rkb.confirm_ready_off())
        await cb.answer()
        return
    try:
        got = await agent.reserve.ready_put(not t.ready)
    except ApiError as e:
        await _refused(cb, e)
        return
    await _section(cb, agent)
    await cb.answer(st_t.ready_on_toast(got.tools) if not t.ready else "Готовность выключена")


@router.callback_query(RsvCB.filter(F.action == "ready_off_yes"))
async def ready_off_yes(cb: CallbackQuery, agent):
    try:
        got = await agent.reserve.ready_put(False)
    except ApiError as e:
        await _refused(cb, e)
        return
    await _section(cb, agent)
    await cb.answer("Готовность выключена" + (" — вступит после возврата" if got.busy else ""))


@router.callback_query(RsvCB.filter(F.action == "rfmine"))
async def rf_mine_toggle(cb: CallbackQuery, agent):
    t = await agent.reserve.toggles()
    if t.rf_mine and t.rf_peer_use is not None:
        # выключение в эпизоде — диалог Т-РТ4: второй сервер сейчас ходит через мои шлюзы
        await edit(cb, st_t.rfmine_off_dialog(t.peer, t.rf_peer_use), rkb.confirm_rfmine_off())
        await cb.answer()
        return
    try:
        await agent.reserve.rf_mine_put(not t.rf_mine)
    except ApiError as e:
        await _refused(cb, e)
        return
    await _section(cb, agent)
    await cb.answer("Шлюзы для резерва: " + ("выкл" if t.rf_mine else "вкл"))


@router.callback_query(RsvCB.filter(F.action == "rfmine_off"))
async def rf_mine_off_yes(cb: CallbackQuery, agent):
    try:
        await agent.reserve.rf_mine_put(False, now=True)     # согласие снято сразу: правило, файервол, st
    except ApiError as e:
        await _refused(cb, e)
        return
    await _section(cb, agent)
    await cb.answer("Шлюзы для резерва: выкл")


@router.callback_query(RsvCB.filter(F.action == "ret"))
async def return_lever(cb: CallbackQuery, agent):
    immediate = not (await agent.reserve.toggles()).ret_immediate
    try:
        await agent.reserve.return_put(immediate)
    except ApiError as e:
        await _refused(cb, e)
        return
    await _section(cb, agent)
    await cb.answer("Возврат пользователей: сразу" if immediate else "Возврат пользователей: по кнопке")


__all__ = ["ready_off_yes", "ready_toggle", "return_lever", "rf_mine_off_yes", "rf_mine_toggle"]
