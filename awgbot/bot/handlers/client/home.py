"""home.py — часть пакета client (см. __init__): главная, «💳 Подписка», помощь, отсрочка и вход в
паузу (вопрос, ввод дней, отмена) — над клиентом агента.

Экраны — пачкой чтений (bot/screens/home); РФ-доступ на них и имя бота для ссылок ещё у прежнего
слоя (bot/screens/homebridge). Отсрочка — действие агента под ключом нажатия. Постановка и снятие
паузы остаются в pause.py на прежнем слое: вокруг них прежний слой говорит держателям устройств.
Уведомление администратору об отсрочке шлётся отсюда, как прежде.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from awgbot.common import config
from awgbot.common import settings
from awgbot.render import timeutil
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import GraceCB, HelpCB, Menu, PauseCB
from awgbot.bot.notifier import notify_one
from awgbot.bot.handlers.common import ask_here, cleanup_content, edit, edit_nav, send_menu
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import home as hs
from awgbot.bot.screens import homebridge
from awgbot.bot.states import PauseDays
from awgbot.proto.errors import ApiError
from .main import router

ADMIN_PAUSE_REFUSED = "Эту паузу поставил администратор — снять её может только он"


async def show_main(target, agent, who, store, *, via_edit: CallbackQuery | None = None) -> None:
    """Главная одним заходом. Держит инвариант «одно активное меню»: новое
    гасит прежнее. Стирает промежуточные служебные сообщения диалога."""
    parts = await hs.main_parts(agent, who)
    if parts is None:
        return
    text, markup = parts
    if via_edit is not None:
        await cleanup_content(via_edit.bot, store, via_edit.message.chat.id,
                              keep=via_edit.message.message_id)      # финишер становится главной
        await edit_nav(via_edit, store, text, markup)
    else:
        await cleanup_content(target.bot, store, target.chat.id)
        await send_menu(target, store, text, markup)


# ── меню ─────────────────────────────────────────────────────────────────────

@router.callback_query(Menu.filter(F.action == "main"))
async def menu_main(cb: CallbackQuery, agent, who, store, state: FSMContext):
    await state.clear()
    await cb.answer()
    await show_main(None, agent, who, store, via_edit=cb)


@router.callback_query(Menu.filter(F.action == "info"))
async def menu_info(cb: CallbackQuery, agent, who):
    parts = await hs.sub_parts(agent, who)
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    await edit(cb, *parts)
    await cb.answer()


# ── помощь (гайды — в handlers/guide.py) ─────────────────────────────────────

@router.callback_query(HelpCB.filter(F.platform == "root"))
async def help_root(cb: CallbackQuery):
    await edit(cb, texts.HELP_INTRO, kb.help_menu())
    await cb.answer()


@router.callback_query(HelpCB.filter(F.platform == "skip"))
async def help_skip(cb: CallbackQuery, agent, who, store):
    await show_main(None, agent, who, store, via_edit=cb)
    await cb.answer()


# ── отсрочка ─────────────────────────────────────────────────────────────────

@router.callback_query(GraceCB.filter(F.action == "take"))
async def grace_take(cb: CallbackQuery, callback_data: GraceCB, agent, who):
    """Пользователь активирует отсрочку. Защита от протухшей кнопки — у агента
    (истёк/использовано/не годовой → неактуально)."""
    pid = dv.profile_of(who)
    if pid is None or callback_data.ref != pid:
        await cb.answer(texts.GRACE_STALE, show_alert=True)
        return
    grace_days = settings.get_int("grace.grace_days", 14)
    try:
        end = await agent.subscription.grace_take(pid)
    except ApiError as e:
        if e.name != "failed":
            raise
        await cb.answer(texts.GRACE_STALE, show_alert=True)
        try:
            await cb.message.edit_reply_markup(reply_markup=None)
        except Exception:                              # noqa: BLE001
            pass
        return
    await edit(cb, texts.grace_activated_client(grace_days, timeutil.fmt_date_ui(timeutil.parse_iso(end))), None)
    if settings.get_bool("notifications.client_events.grace", True):
        profile = await agent.users.get(pid)
        await notify_one(cb.message.bot, config.ADMIN_ID,
                         texts.grace_activated_admin(texts.profile_link(profile, homebridge.bot_username()),
                                                     grace_days))
    await cb.answer(texts.grace_taken_toast(grace_days))


# ── пауза подписки: вопрос, ввод дней, отмена ───────────────────────────────

async def show_sub(cb: CallbackQuery, agent, who) -> None:
    parts = await hs.sub_parts(agent, who)
    if parts is not None:
        await edit(cb, *parts)


@router.callback_query(PauseCB.filter(F.action == "ask"))
async def pause_ask(cb: CallbackQuery, callback_data: PauseCB, agent, who, state: FSMContext):
    await state.clear()
    pid = dv.profile_of(who)
    if pid is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    avail, sub, where = await agent.batch(agent.subscription.pause_available.call(pid),
                                          agent.subscription.get.call(pid), agent.mail.resume_where.call())
    if avail <= 0:
        if sub.kind == "year":
            await cb.answer(texts.pause_limit_exhausted(), show_alert=True)
        else:
            await cb.answer(texts.pause_unavailable(), show_alert=True)
        return
    await edit(cb, texts.pause_ask(avail, email_resume=bool(where.enabled)), kb.pause_kb(pid, avail))
    await cb.answer()


@router.callback_query(PauseCB.filter(F.action == "other"))
async def pause_other(cb: CallbackQuery, callback_data: PauseCB, agent, who, store, state: FSMContext):
    pid = dv.profile_of(who)
    if pid is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    avail = await agent.subscription.pause_available(pid)
    await state.set_state(PauseDays.value)
    await ask_here(cb, store, state, texts.pause_other_prompt(avail), "sub", client_id=pid)
    await cb.answer()


async def user_pause_guard(cb: CallbackQuery, agent, who) -> bool:
    """True — у пользователя активна ЕГО СОБСТВЕННАЯ пауза (mode=user)."""
    fresh = await hs.read_subject(agent, who)
    if fresh is None or not fresh.is_paused:
        await cb.answer(ui.Toast.not_paused, show_alert=True)
        await show_sub(cb, agent, who)
        return False
    if fresh.pause_mode != "user":
        await cb.answer(ADMIN_PAUSE_REFUSED, show_alert=True)
        await show_sub(cb, agent, who)
        return False
    return True


@router.callback_query(PauseCB.filter(F.action == "cancel"))
async def pause_cancel(cb: CallbackQuery, callback_data: PauseCB, agent, who, state: FSMContext):
    await state.clear()
    await show_sub(cb, agent, who)
    await cb.answer()


__all__ = ["ADMIN_PAUSE_REFUSED", "grace_take", "help_root", "help_skip", "menu_info", "menu_main", "pause_ask",
           "pause_cancel", "pause_other", "show_main", "show_sub", "user_pause_guard"]
