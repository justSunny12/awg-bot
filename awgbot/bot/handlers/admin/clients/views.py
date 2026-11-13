"""views.py — часть пакета clients (см. __init__): экраны профиля над клиентом агента — «✏️ Изменить»,
приглашения к имени, лимитам и периоду, тумблер «уведомить», продление, снятие паузы, удаление и новое
приглашение.

Чтения — пачкой экрана (bot/screens/profiles), новое приглашение — действием агента под ключом нажатия;
отказ со словами — словами реестра отказов (bot/texts/refusals), без слов — наверх, как прежде. Права
на профиль решает агент: профиля нет или нажал не администратор — для экрана одно, «профиля нет».
Запись условий профиля (лимиты, период, продление, снятие паузы, удаление) делает прежний слой — там
же уведомления пользователю и держателям (edit, extend, delete); карточка профиля — тоже его экран,
переход туда — мостом реестра экранов (bot/screens/bridge).

Обработчики регистрируются на роутере пакета сразу за карточкой: их фильтры с прочими обработчиками
пакета не пересекаются (у каждого своё действие), поэтому порядок проверки прежний по смыслу.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import ClientCB, Menu, PeriodCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import ask_here, call, drop_message, edit, send_menu
from awgbot.bot.screens import bridge
from awgbot.bot.screens import profiles as pf
from awgbot.bot.states import EditName, EditPeriod
from awgbot.proto.errors import ApiError
from .card import router
from .notify import notify_on, reset_notify

ROLE = "admin"


async def _profile_or_alert(cb: CallbackQuery, agent, number: int):
    found = await pf.profile(agent, number)
    if found is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
    return found


@router.callback_query(ClientCB.filter(F.action == "edit"))
async def client_edit(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    await state.clear()
    parts = await pf.edit_screen(agent, callback_data.client_id)
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


# ── приглашения к вводу на месте экрана ──────────────────────────────────────

@router.callback_query(ClientCB.filter(F.action == "edit_name"))
async def edit_name_start(cb: CallbackQuery, callback_data: ClientCB, agent, store, state: FSMContext):
    found = await _profile_or_alert(cb, agent, callback_data.client_id)
    if found is None:
        return
    await state.set_state(EditName.value)
    # у профиля администратора карточки нет: после ввода — туда, откуда он правил имя
    await ask_here(cb, store, state, texts.client_name_prompt(found),
                   "cl" if found.admin else "edit", found.id, client_id=found.id)
    await cb.answer()


@router.callback_query(ClientCB.filter(F.action == "edit_limit"))
async def edit_limit_start(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    got = await pf.with_seats(agent, callback_data.client_id)
    if got is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await state.clear()
    await reset_notify(state)
    await edit(cb, *pf.limit_parts(*got))
    await cb.answer()


@router.callback_query(ClientCB.filter(F.action == "edit_traffic"))
async def edit_client_traffic_start(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    found = await _profile_or_alert(cb, agent, callback_data.client_id)
    if found is None:
        return
    await state.clear()
    await reset_notify(state)
    await edit(cb, *pf.traffic_parts(found))
    await cb.answer()


@router.callback_query(ClientCB.filter(F.action == "edit_period"))
async def edit_period_start(cb: CallbackQuery, callback_data: ClientCB, agent, store, state: FSMContext):
    found = await _profile_or_alert(cb, agent, callback_data.client_id)
    if found is None:
        return
    await state.set_state(EditPeriod.start)
    await state.update_data(ctx_kind="edit", ctx_ref=found.id, client_id=found.id, notify=True,
                            ask_msg=cb.message.message_id)
    await edit(cb, *pf.period_parts(found, end=False))
    await call(store.add_content_msg_id, cb.message.chat.id, cb.message.message_id)
    await cb.answer()


# ── тумблер «уведомить пользователя» ─────────────────────────────────────────

def _cancel_to(data: dict):
    return Menu(action="expiring").pack() if data.get("return_to") == "expiring" else None


@router.callback_query(ClientCB.filter(F.action.startswith("ntf_")))
async def notify_toggle(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    """Переключить тумблер и перерисовать экран, на котором он стоит (одной пачкой)."""
    screen = callback_data.action[len("ntf_"):]
    number = int(callback_data.client_id)
    extra = {"cli_devs": [agent.devices.count.call(number)],
             "extend": [agent.subscription.remaining.call(number)]}.get(screen, []) if number else []
    got = await pf.read(agent, number, *extra)
    if got is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    found = got[0]
    notify = not await notify_on(state)
    await state.update_data(notify=notify)
    if screen == "cli_devs":
        await edit(cb, *pf.limit_parts(found, int(got[1]), notify))
    elif screen == "cli_traffic":
        await edit(cb, *pf.traffic_parts(found, notify))
    elif screen == "period":
        await edit(cb, *pf.period_parts(found, end=await state.get_state() == EditPeriod.end.state, notify=notify))
    elif screen == "extend":
        data = await state.get_data()
        await edit(cb, *pf.extend_parts(found, int(got[1]), await pf.bot_name(cb.bot),
                                        keep=bool(data.get("keep", True)), notify=notify, cancel_to=_cancel_to(data)))
    elif screen == "resume":
        await edit(cb, *pf.resume_parts(found, await pf.bot_name(cb.bot), notify))
    await cb.answer()


# ── продление: экран и тумблер остатка ───────────────────────────────────────

@router.callback_query(ClientCB.filter(F.action.in_(("extend", "extend_exp"))))
async def extend_start(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    """extend_exp — из списка истекающих: после продления или отмены —
    обратно в список, пока он не пуст."""
    if callback_data.action == "extend_exp":
        await state.update_data(return_to="expiring")
    await state.update_data(keep=True)
    await reset_notify(state)
    screen = await pf.extend_screen(agent, callback_data.client_id, await pf.bot_name(cb.bot),
                                    cancel_to=_cancel_to(await state.get_data()))
    if screen is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *screen)
    await cb.answer()


@router.callback_query(PeriodCB.filter((F.ctx == "extend") & (F.kind == "keep_tgl")))
async def extend_keep_toggle(cb: CallbackQuery, callback_data: PeriodCB, agent, state: FSMContext):
    keep = bool(callback_data.keep)
    await state.update_data(keep=keep)
    screen = await pf.extend_screen(agent, callback_data.ref, await pf.bot_name(cb.bot), keep=keep,
                                    notify=await notify_on(state), cancel_to=_cancel_to(await state.get_data()))
    if screen is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *screen)
    await cb.answer()


@router.callback_query(ClientCB.filter(F.action == "resume_pause"))
async def admin_resume_pause(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    """Запасной выход из паузы пользователя (пользователь заперся: Telegram только через
    этот VPN): подтверждение с тумблером уведомления."""
    found = await _profile_or_alert(cb, agent, callback_data.client_id)
    if found is None:
        return
    if not found.pause_active_since:
        await cb.answer(ui.Toast.not_paused, show_alert=True)
        await bridge.edit_screen(cb, "cl", found.id, ROLE)     # карточка — экран прежнего слоя
        return
    await state.clear()
    await reset_notify(state)
    await edit(cb, *pf.resume_parts(found, await pf.bot_name(cb.bot)))
    await cb.answer()


# ── новое приглашение и вопрос об удалении ───────────────────────────────────

async def _invite_menu(message: Message, store, found: pf.Profile, code: str) -> None:
    """Новое приглашение одним сообщением-меню: текст для пересылки, черта, сводка профиля;
    кнопки отправки и копирования несут только текст приглашения."""
    bot = (await message.bot.me()).username
    link = f"https://t.me/{bot}?start={code}"
    await send_menu(message, store, texts.invite_screen(link, found, new=False),
                    kb.invite_menu(texts.invite_plain(link), link, found.id))


@router.callback_query(ClientCB.filter(F.action == "regen_invite"))
async def regen_invite(cb: CallbackQuery, callback_data: ClientCB, agent, store):
    found = await _profile_or_alert(cb, agent, callback_data.client_id)
    if found is None:
        return
    try:
        issued = await agent.users.invite(found.id)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await cb.answer("Приглашение перевыпущено")
    await drop_message(cb, store)
    await _invite_menu(cb.message, store, found, issued.code)


@router.callback_query(ClientCB.filter(F.action == "delete"))
async def client_delete_confirm(cb: CallbackQuery, callback_data: ClientCB, agent):
    parts = await pf.delete_screen(agent, callback_data.client_id)
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


__all__ = ["admin_resume_pause", "client_delete_confirm", "client_edit", "edit_client_traffic_start",
           "edit_limit_start", "edit_name_start", "edit_period_start", "extend_keep_toggle", "extend_start",
           "notify_toggle", "regen_invite"]
