"""fleetacts.py — кнопки набора обновлений над клиентом агента: диалог «⬆️ Обновить до vX?»,
«⬆️ Обновить», «🔁 Повторить» (на итоге хода и в разделе), «⬅️ Отмена», тумблер уведомлений в разделе
и «Не уведомлять» на уведомлении, «🔁 Повторить» под уведомлением о неудачном догоне шлюза.

Чтения — пачкой, действия — операциями модуля обновлений агента от нажавшего под ключом события;
отказ со словами — всплывашкой словами реестра (bot/texts/refusals), без слов — наверх. Чего у агента
для бота нет, идёт мостом прежнего слоя (handlers/fleet): текст живого сообщения нового хода, такт
набора сразу после кнопки и снятие кнопок прежних окон итога — почему, сказано там.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram.types import CallbackQuery

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.errors import error_toast, spoken
from awgbot.bot.handlers import fleet as live
from awgbot.bot.handlers.common import call, cleanup_content, drop_message, edit_nav
from awgbot.bot.screens import fleet as view
from awgbot.bot.texts import fleet as ft
from awgbot.bot.texts import fleetwords
from awgbot.bot.texts.refusals.updates import GW_RETRY_NOTHING
from awgbot.proto.errors import ApiError

Rerender = Callable[[], Awaitable[Any]]
SLOTS = range(1, 65)                                    # номера слотов в договоре


async def _is_live_menu(cb: CallbackQuery, store) -> bool:
    try:
        shown = await call(store.get_nav_message_id, cb.message.chat.id)
    except Exception:                                     # noqa: BLE001
        return False
    return shown is not None and shown == cb.message.message_id


async def _refused(cb: CallbackQuery, e: ApiError) -> None:
    """Отказ агента со словами — всплывашкой; без слов — наверх (обработчик ошибок диспетчера)."""
    if not spoken(e):
        raise e
    await cb.answer(error_toast(e), show_alert=True)


async def install(cb: CallbackQuery, tag: str, agent, store, rerender: Rerender | None = None) -> None:
    """«⬆️ Обновить до vX» (раздел, уведомление) — диалог с порядком обновления. Цель — по
    сохранённому списку, без сети; сменилась — всплывашка. Одна пачка: что известно о цели, идёт ли
    ход и план к цели с кнопки."""
    state, running, plan = await agent.batch(agent.updates.state.call(), agent.updates.fleet_running.call(),
                                             agent.updates.fleet_plan.call(view.asked(tag)))
    if running:
        await cb.answer(ft.UPDATE_RUNNING_TOAST, show_alert=True)
        return
    target = state.target
    if not target or not tag or target != tag:
        await cb.answer(texts.UPDATE_TARGET_CHANGED_TOAST if target else texts.UPDATE_NOTHING, show_alert=True)
        if rerender is not None and await _is_live_menu(cb, store):
            await rerender()
        return
    if state.blocked is not None:
        await cb.answer(texts.update_blocked_toast(fleetwords.blocked(state.blocked)), show_alert=True)
        return
    text, markup = ft.fleet_confirm(view.dialog(plan)), kb.fleet_confirm(target)
    if await _is_live_menu(cb, store):
        await edit_nav(cb, store, text, markup)
    else:
        try:
            await cb.message.edit_text(text, reply_markup=markup)
        except Exception:                                 # noqa: BLE001
            pass
    await cb.answer()


async def cancel(cb: CallbackQuery, store, rerender: Rerender | None = None) -> None:
    """«⬅️ Отмена» диалога: из живого меню — раздел; уведомление — прочь."""
    await cb.answer()
    if rerender is not None and await _is_live_menu(cb, store):
        await rerender()
        return
    await drop_message(cb, store)


async def start(cb: CallbackQuery, tag: str, agent, store) -> None:
    """«⬆️ Обновить»: сначала свежий список с GitHub (не ответил — хода нет), затем ход; диалог и
    контент — прочь, живое сообщение — одно, без звука."""
    checked = await agent.updates.check()
    if checked.failed:
        await cb.answer(texts.UPDATE_CHECK_FAILED_TOAST, show_alert=True)
        return
    try:
        await agent.updates.fleet_start(view.asked(tag))
    except ApiError as e:                                 # ход идёт, цель сменилась, пара серверов — словами
        await _refused(cb, e)
        return
    run = (await agent.updates.fleet_plan()).run
    if run is not None and run.message is not None:
        # повтор того же нажатия: агент отдал прежний исход, а живое сообщение у хода уже есть —
        # как прежде на второе нажатие, «ход уже идёт», второго живого сообщения нет
        await cb.answer(ft.UPDATE_RUNNING_TOAST, show_alert=True)
        return
    await _begin(cb, agent, store, drop=True)


async def retry(cb: CallbackQuery, agent, store) -> None:
    """«🔁 Повторить»: набор заново с того, что стоит; догоны — заново."""
    try:
        await agent.updates.fleet_retry()
    except ApiError as e:                                 # отказ резерва — словами, как у «⬆️ Обновить»
        await _refused(cb, e)
        return
    if not await agent.updates.fleet_running():
        await cb.answer(texts.UPDATE_STARTING)
        await live.tick()
        return
    on_menu = await _is_live_menu(cb, store)
    if not on_menu:
        try:
            await cb.message.edit_reply_markup(reply_markup=None)   # итог прошлого хода остаётся в истории
        except Exception:                                 # noqa: BLE001
            pass
    await _begin(cb, agent, store, drop=on_menu)


async def _begin(cb: CallbackQuery, agent, store, *, drop: bool) -> None:
    """Живое сообщение нового хода и первый такт; drop — убрать сообщение с кнопкой (диалог или
    раздел)."""
    await cb.answer(texts.UPDATE_STARTING)
    chat_id = cb.message.chat.id
    await live.dismiss_reports(cb.bot)
    await cleanup_content(cb.bot, store, chat_id)
    if drop:
        await drop_message(cb, store)
    sent = await cb.bot.send_message(chat_id, await live.live_text(), disable_notification=True)
    await agent.updates.fleet_message_put(chat_id, sent.message_id)
    await live.tick()


async def mute(cb: CallbackQuery, agent) -> None:
    """«Не уведомлять об обновлениях» на уведомлении — глушит автоуведомления и стартовую проверку;
    само уведомление убираем, ручная кнопка в разделе остаётся живой."""
    await agent.updates.mute(True)
    await cb.answer(texts.UPDATES_MUTED_TOAST)
    try:
        await cb.message.delete()
    except Exception:                                     # noqa: BLE001
        pass


async def toggle_mute(cb: CallbackQuery, agent) -> None:
    """Тумблер уведомлений в разделе: заглушка — у агента, не ключ conf; проверка по расписанию идёт
    в любом случае — ради строки «⬆️ Доступна vX»."""
    muted = (await agent.updates.state()).muted
    await agent.updates.mute(not muted)
    await cb.answer(texts.updates_notify_toast(enabled=muted))


async def gw_retry(cb: CallbackQuery, slot: int, agent) -> None:
    """«🔁 Повторить» под уведомлением о неудачном догоне шлюза: не ждать расписания повтора —
    команда уходит этим же тактом."""
    if slot not in SLOTS:                                 # такого слота быть не может — и повторять нечего
        await cb.answer(GW_RETRY_NOTHING, show_alert=True)
        return
    try:
        await agent.updates.fleet_gw_retry(slot)
    except ApiError as e:                                 # без кворума, ход идёт, повторять нечего
        await _refused(cb, e)
        return
    await cb.answer("Повторяю обновление шлюза")
    await live.tick()


__all__ = ["cancel", "gw_retry", "install", "mute", "retry", "start", "toggle_mute"]
