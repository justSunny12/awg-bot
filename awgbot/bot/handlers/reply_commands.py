"""
handlers/reply_commands.py — кнопки действий на уведомлениях (NoteCB),
«✖️ Отмена» под приглашением к вводу (инлайн, CancelCB) и reply-кнопка
«✖️ Отмена» у поля ввода (старый образец — живёт одну версию для чатов, где
ввод был открыт в момент обновления). «Скрыть» — handlers/hide.

Инлайн-«Отмена» нужна обеим ролям — фабрика make_cancel_router(), свой Router
на диспетчер (bot/routers.py, до общих разделов). Модульный router (NoteCB и
reply-«Отмена») включает только основной бот — сразу за загородкой лишённого
кворума (handlers/fenced: она берёт и кнопки уведомлений), до общих разделов
настроек (bot/sections): reply-«Отмена» ловится по точному
тексту + StateFilter("*") раньше FSM-хендлеров (иначе записалась бы как
значение или имя).
"""
from __future__ import annotations

import asyncio

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import store
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, NoteCB
from awgbot.bot.handlers.common import call, edit_nav, show_main_menu
from awgbot.bot.texts.reserve import quorum as qt
from awgbot.domain.services.types import ServiceError

router = Router(name="reply_commands")


async def on_cancel_inline(cb: CallbackQuery, callback_data: CancelCB, state: FSMContext,
                           services, role: str = "", client=None):
    """«✖️ Отмена» под приглашением к вводу: диалог сброшен, экран-контекст —
    на месте приглашения, без сообщения-следа. Роль — из middleware, экран —
    из реестра; нет экрана — главная роли."""
    from awgbot.bot import screens
    from awgbot.bot.handlers import pick
    await pick.clear_keep(state)                      # отметки экрана-контекста не применены — не терять
    parts = await screens.render(callback_data.kind, callback_data.ref, services=services,
                                 role=role, client=client, chat_id=cb.message.chat.id, state=state)
    if parts is None:
        parts = await screens.render("main", services=services, role=role, client=client,
                                     chat_id=cb.message.chat.id)
    await cb.answer()
    if parts is None:
        return
    await edit_nav(cb, services, *parts)
    # приглашение снова стало экраном: из служебных долой, иначе уборка при
    # возврате в меню снесёт живое меню
    await call(store.of(services).remove_content_msg_id, cb.message.chat.id, cb.message.message_id)


def make_cancel_router() -> Router:
    """«✖️ Отмена» под приглашением к вводу — у обеих ролей; свой Router на
    каждый диспетчер."""
    r = Router(name="cancel")
    r.callback_query(CancelCB.filter())(on_cancel_inline)
    return r


@router.callback_query(NoteCB.filter())
async def on_note_action(cb: CallbackQuery, callback_data: NoteCB, state: FSMContext,
                         services, role: str = "", client=None):
    """Кнопка действия на уведомлении: кнопки снимаются (текст остаётся в
    истории), экран приходит новым живым меню. Роль — из middleware; чужая
    подсказка (пользователя у админа и наоборот) — главная роли."""
    from awgbot.bot import screens
    from awgbot.bot.handlers import guest as guest_fence
    from awgbot.bot.handlers.common import send_menu, cleanup_content
    kind, ref = callback_data.kind, callback_data.ref
    guest = bool(getattr(services, "guest", False))
    if guest and role == "admin" and kind in guest_fence.GUEST_NOTES_REFUSED:
        # гость: запись и шлюзы — хост основы; кнопки остаются, как у прочих отказов
        await guest_fence.refuse(cb)
        return
    await state.clear()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:                                 # noqa: BLE001
        pass
    if kind == "rsv_record_back" and role == "admin":
        # Т-РУ16: запись указывает не сюда, а переезда не было — вернуть её на себя
        try:
            why = await asyncio.to_thread(services.reserve_record_return)
        except ServiceError as e:
            why = str(e)
        await cb.answer("Запись возвращена на этот сервер" if not why else f"Запись не изменена: {why}"[:200],
                        show_alert=bool(why))
        return
    if kind == "gw_retry" and role == "admin":
        # неудачный догон шлюза: не ждать расписания повтора — команда ближайшим тактом
        try:
            why = await asyncio.to_thread(services.fleet_gw_retry, int(ref))
        except ServiceError as e:
            await cb.answer(ui.toast_cap(e), show_alert=True)
            return
        if why == "fenced":
            await cb.answer(qt.ADMIN_FENCED, show_alert=True)
            return
        if why == "running":
            await cb.answer("Обновление уже идёт", show_alert=True)
            return
        if why:
            await cb.answer("Повторять нечего: шлюз не ждёт повтора", show_alert=True)
            return
        await cb.answer("Повторяю обновление шлюза")
        from awgbot.runtime.linkserver import upd as fleet_upd
        await fleet_upd.fleet_run_tick(services)
        return
    if kind == "gwcfg":
        # «📤 Конфигурация» на уведомлении выпусков до 3.3.1: файла перевыпуска
        # больше нет — кнопка устаревшая (снимается со следующим сдвигом минимума)
        from awgbot.bot.handlers.stale import answer_stale
        await answer_stale(cb, services, role, client)
        return
    screen_kind = {"extend": "extend", "unassigned": "unassigned", "sub": "sub", "gw": "gw"}.get(kind, "main")
    if role != "admin" and screen_kind in ("extend", "unassigned", "gw"):
        screen_kind = "main"
    if guest and screen_kind == "gw":
        screen_kind = "main"                          # шлюзы у гостя — хост основы
    if role == "admin" and screen_kind == "sub":
        screen_kind = "main"
    parts = await screens.render(screen_kind, ref, services=services, role=role, client=client,
                                 chat_id=cb.message.chat.id)
    if parts is None:
        parts = await screens.render("main", services=services, role=role, client=client,
                                     chat_id=cb.message.chat.id)
    await cb.answer()
    if parts is None:
        return
    await cleanup_content(cb.bot, services, cb.message.chat.id)
    await send_menu(cb.message, services, *parts)


@router.message(F.text == kb.BTN_CANCEL, StateFilter("*"))
async def on_cancel(message: Message, state: FSMContext, services,
                    role: str = "", client=None):
    """✖️ Отмена — прервать текстовый диалог в любом состоянии. Финишер называет,
    что именно отменено (по группе состояний), и несёт снятие reply-клавы
    (чтобы «Отмена» не висела); затем — главное меню роли."""
    from awgbot.bot import texts
    what = texts.cancelled(await state.get_state())
    await state.clear()
    await message.answer(what, reply_markup=kb.reply_hide())
    await show_main_menu(message, services, role, client)


__all__ = ["router", "make_cancel_router", "on_cancel_inline"]
