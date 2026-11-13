"""renew.py — часть пакета clients (см. __init__): продление (срок выбран) и снятие паузы
администратором — над клиентом агента (экраны продления и вопрос о снятии паузы — views.py).

Продление — `subscription.extend`, снятие паузы — `subscription.resume` от администратора, обе от
`telegram:<номер>` под ключом нажатия; пользователю — по тумблеру «уведомить» (держателям его
устройств модуль подписок говорит всегда). Итог — след в чате, следом — откуда пришли: список
истекающих (пока не пуст) или карточка профиля.

Регистрируется последним в пакете: выбор срока продления ловит все сроки продления, а тумблер
остатка (views.py) обязан стоять раньше него.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import ClientCB, PeriodCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit, send_menu
from awgbot.bot.screens import bridge
from awgbot.bot.screens import counters as ct
from awgbot.bot.screens import profiles as pf
from awgbot.bot.texts.refusals.users import unknown_period
from awgbot.common import config
from awgbot.proto.errors import ApiError
from awgbot.render import timeutil
from .card import router
from .cards import card_parts, show_card
from .edit import _client_or_alert
from .notify import notify_on, tells_owner

ROLE = "admin"


def _end(moment: str | None):
    """Конец периода из ответа модуля — датой в поясе показа; без срока — `None`."""
    return timeutil.parse_iso(moment) if moment else None


async def _card_or_main(cb: CallbackQuery, agent, store, number: int, bot: str) -> None:
    """Карточка профиля новым сообщением рядом со следом; профиля нет — главная."""
    parts = await card_parts(agent, number, bot)
    if parts is None:
        parts = await bridge.main_parts(cb.message, ROLE)
    if parts is not None:
        await send_menu(cb.message, store, *parts, keep_id=cb.message.message_id)


# ─────────────────────────────────────────────────────────────────────────────
# Продление: срок сразу, «остаток» и «уведомить» — тумблерами над сроками
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(PeriodCB.filter(F.ctx == "extend"))
async def extend_period_chosen(cb: CallbackQuery, callback_data: PeriodCB, agent, who, store, state: FSMContext):
    """Срок выбран — продление сразу; остаток — по тумблеру в колбэке,
    уведомление пользователю — по тумблеру в FSM. «∞» и бессрочная подписка —
    не продление: срок задаётся в «✏️ Изменить»."""
    data = await state.get_data()
    if callback_data.kind == "never":
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    found = await pf.profile(agent, callback_data.ref)
    if found is not None and not found.period_end:
        await cb.answer(texts.EXTEND_FOREVER_TOAST, show_alert=True)
        return
    await state.clear()
    await _do_extend(cb, agent, who, store, callback_data.ref, callback_data.kind, keep=bool(callback_data.keep),
                     return_to=data.get("return_to"), notify=bool(data.get("notify", True)), found=found)


async def _do_extend(cb, agent, who, store, number: int, kind: str, keep: bool, return_to: str | None = None,
                     notify: bool = True, found: pf.Profile | None = None):
    """Итог — след в чате, следом — откуда пришли: список истекающих (пока
    не пуст) или карточка профиля."""
    if kind not in config.PERIOD_CHOICES:
        # тот же перечень видов, что у агента: отказ — заранее, теми же словами
        await cb.answer(ui.toast(unknown_period(kind)), show_alert=True)
        return
    try:
        # пользователю о продлении — по тумблеру (держателям его устройств — всегда)
        got = await agent.subscription.extend(int(number), kind, keep, owner=tells_owner(found, notify))
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    new_end = _end(got.end)
    fresh = await pf.profile(agent, number)
    bot = await pf.bot_name(cb.bot)
    await cb.answer(texts.extended_toast(new_end))
    await edit(cb, texts.extended_note(fresh, kind, new_end, pf.credit(got.credit), bot), None)
    if return_to == "expiring" and await agent.subscription.expiring():
        await send_menu(cb.message, store, *await ct.expiring_screen(agent, who, cb.message.chat.id, bot),
                        keep_id=cb.message.message_id)
        return
    await _card_or_main(cb, agent, store, int(number), bot)


# ── администратор снимает паузу пользователя ─────────────────────────────────

@router.callback_query(ClientCB.filter(F.action == "resume_pause_yes"))
async def admin_resume_pause_yes(cb: CallbackQuery, callback_data: ClientCB, agent, store, state: FSMContext):
    """Та же операция снятия, что у пользователя, — от администратора; держателям его устройств —
    всегда, пользователю — по тумблеру."""
    found = await _client_or_alert(cb, agent, callback_data.client_id)
    if found is None:
        return
    notify = await notify_on(state)
    await state.clear()
    try:
        got = await agent.subscription.resume(found.id, "admin", owner=tells_owner(found, notify))
    except ApiError as e:
        if e.name != "failed":
            raise
        await cb.answer(ui.Toast.not_paused, show_alert=True)
        await show_card(cb, agent, found.id, answer=False)
        return
    bot = await pf.bot_name(cb.bot)
    await cb.answer(ui.Toast.pause_lifted)
    await edit(cb, texts.resumed_note(found, int(got.days), _end(got.end), bot), None)
    parts = await card_parts(agent, found.id, bot)
    if parts is not None:
        await send_menu(cb.message, store, *parts, keep_id=cb.message.message_id)


__all__ = ["_do_extend", "admin_resume_pause_yes", "extend_period_chosen"]
