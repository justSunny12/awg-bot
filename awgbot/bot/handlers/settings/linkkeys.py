"""linkkeys.py — «🔑 Ключи линка» в «⚙️ Настройки → 🔧 Сервис»: выбор шлюза, диалог, запуск смены ключей.

Кнопка редкая и аварийная (утечка файла первого применения, засвеченная
обфускация линка), поэтому живёт в «Сервисе» рядом с перезапусками и
переездом, а не на рабочих экранах шлюза. Карточка слота показывает только
состояние перехода. Регистрируется раньше общего do (actions).

Выбор шлюза и диалог читают модуль слотов агента (слоты, умеющие смену каналом, и карточку слота).
Сама смена — одна операция агента под ключом нажатия: новые ключи и предложение шлюзу на связи
(ответ — ушло ли оно сейчас); отказ — словами реестра отказов всплывашкой. Раздел «🔧 Сервис» с
итогом рисуют общие разделы над сервисами — мостом (slotbridge)."""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit, edit_nav
from awgbot.bot.screens import with_note
from awgbot.bot.texts.routing.dialogs import gateway_keys_note
from awgbot.proto.errors import ApiError

from . import slotbridge
from ._router import router
from .slotcards import _state

_BUSY = ("staged", "asked", "switched")


@router.callback_query(SetCB.filter((F.sec == "lk") & (F.act == "do")))
async def linkkeys_action(cb: CallbackQuery, callback_data: SetCB, agent, store):
    """pick — выбор шлюза (один — сразу диалог); ask — диалог по слоту;
    yes — смена запущена, «🔧 Сервис» с итогом первой строкой."""
    key = callback_data.key
    if key == "pick":
        slots = [(s.slot, s.name) for s in await agent.slots.rekey_slots()]
        if not slots:
            await cb.answer(ui.toast("Сменить ключи линка по каналу конфигурации не у кого: нужен агент шлюза v3.3.0"),
                            show_alert=True)
            return
        if len(slots) > 1:
            await edit(cb, texts.GATEWAY_KEYS_PICK, kb.gateway_keys_pick(slots))
            await cb.answer()
            return
        await _ask(cb, agent, slots[0][0])
        return
    try:
        slot = int(callback_data.val or 0)
    except ValueError:
        slot = 0
    if key == "ask" and slot:
        await _ask(cb, agent, slot)
        return
    if key == "yes" and slot:
        await _yes(cb, agent, store, slot)
        return
    await cb.answer(ui.Toast.stale, show_alert=True)


async def _ask(cb: CallbackQuery, agent, slot: int) -> None:
    """Диалог: переход уже идёт (у этого слота или у другого) — всплывашка."""
    st = await _state(cb, agent, slot, lazy_ping=False)
    if st is None:
        return
    if (st.get("rekey") or {}).get("state") in _BUSY:
        await cb.answer(ui.toast("Смена ключей уже идёт"), show_alert=True)
        return
    for other in st["states"]:
        if other["gateway"].id != st["gateway"].id and (other.get("rekey") or {}).get("state") in _BUSY:
            await cb.answer(ui.toast(f"Идёт смена ключей у {other['display']} — дождись итога"), show_alert=True)
            return
    live_standby = any(o["gateway"].id != st["gateway"].id and not o.get("active")
                       and o.get("link_ok") and not o.get("unavailable") for o in st["states"])
    await edit(cb, texts.gateway_keys_ask(st, live_standby), kb.gateway_keys_confirm(st["gateway"].id))
    await cb.answer()


async def _yes(cb: CallbackQuery, agent, store, slot: int) -> None:
    """«🔑 Сменить»: новые ключи — в .next обеих сторон, приглашение уходит шлюзу
    по каналу сейчас (на связи) или при подключении; «🔧 Сервис» с итогом."""
    try:
        got = await agent.slots.rekey(slot)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    # не на связи — ключи записаны и ждут подключения: «ушли» было бы неправдой;
    # у шлюза без бота подтверждают командой на нём
    no_bot = (await agent.slots.bot(slot)).no_bot
    text, markup = await slotbridge.svc_screen()
    await edit_nav(cb, store, with_note(text, gateway_keys_note(got.sent, no_bot)), markup)
    await cb.answer()
