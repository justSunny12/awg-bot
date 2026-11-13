"""slotremove.py — снятие слота шлюза над клиентом агента: вопрос «🛑 Не шлюз?» (с карточки слота, из
карточки устройства и со старых сообщений без слота) и снятие.

Вопрос читает карточку слота (slotcards.state_of), снятие — операция агента `slots.remove` под
ключом нажатия: она перекладывает трафик на живой слот, снимает линк и токен бота и отвечает, несёт
ли теперь трафик другой слот и какая строка токена осталась в файле окружения. Отказ перекладки
трафика — словами реестра отказов на экране «🛰 Шлюзы» (чтениями агента — slotcards.list_screen).

Регистрируется импортом из slots.py рядом с карточкой: фильтры с соседними не пересекаются.
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import GwMarkCB, GwSlotCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers.common import card_from_main, edit
from awgbot.bot.screens import with_note
from awgbot.bot.screens import slots as sc
from awgbot.proto.errors import ApiError

from ._router import router
from .gwmark import _slot_of
from .slotcards import _state, list_screen


async def _remove_ask(cb: CallbackQuery, agent, slot: int) -> None:
    st = await _state(cb, agent, slot, lazy_ping=False)
    if st is None:
        return
    dev = st.get("device")
    if dev is None:
        await cb.answer(ui.Toast.no_slot_device, show_alert=True)
        return
    other = next((x for x in st["states"] if x["gateway"].id != slot), None)
    await cb.answer()
    await edit(cb, texts.gateway_remove_ask(dev, state=st, other=other),
               kb.gateway_remove_confirm(slot))


@router.callback_query(GwSlotCB.filter(F.action == "remove_ask"))
async def gw_slot_remove_ask(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    await _remove_ask(cb, agent, callback_data.slot)


@router.callback_query(GwMarkCB.filter(F.action == "remove_ask"))
async def gateway_remove_ask(cb: CallbackQuery, callback_data: GwMarkCB, agent):
    """«🛑 Не шлюз?» из карточки устройства и старые сообщения без слота."""
    slot = _slot_of(callback_data)
    if not slot and callback_data.device_id:
        slot = await agent.slots.by_device(callback_data.device_id) or 0
    if not slot:
        # слот 1 — тот, что достался из прежней схемы с одним шлюзом; его нет — первый по порядку
        found = [s.id for s in await agent.slots.list()]
        if not found:
            await cb.answer("Шлюз не назначен", show_alert=True)
            return
        slot = 1 if 1 in found else found[0]
    await _remove_ask(cb, agent, slot)


async def _first_slot(agent) -> int:
    """Слот кнопки без номера (старые сообщения): слот 1 — тот, что достался из прежней схемы с одним
    шлюзом; его нет — первый по номеру; слотов нет — 0."""
    found = [int(s.id) for s in await agent.slots.list()]
    return 1 if 1 in found else (min(found) if found else 0)


@router.callback_query(GwSlotCB.filter(F.action == "remove_yes"))
async def gw_slot_remove_yes(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    await cb.answer("Снимаю…")
    slot = callback_data.slot or await _first_slot(agent)
    try:
        got = await agent.slots.remove(slot) if sc.numbered(slot) else None
    except ApiError as e:
        if sc.gone(e):
            got = None
        elif not spoken(e):
            raise
        else:
            # перекладка трафика на другой слот отказала — слот на месте: причина и экран
            # слотов, а не упавший обработчик без ответа
            text, markup = await list_screen(agent, cb.message.chat.id)
            await edit(cb, with_note(text, error_line(e)), markup)
            return
    if got is None or got.device is None:
        await edit(cb, "Шлюз и так не назначен", kb.settings_back("rt"))
        return
    card_from_main(cb.message.chat.id, False)
    text, markup = await list_screen(agent, cb.message.chat.id)
    dev = sc.DeviceView(id=int(got.device), name=got.name, traffic_rx_month=0, traffic_tx_month=0)
    note = texts.gateway_removed(dev, True if got.active else None)
    if got.token_var:
        # запись env не удалась — журнал молчать не должен: что и где убрать руками
        note += "\n" + texts.gw_token_not_forgotten(got.name, got.token_var, got.token_path)
    await edit(cb, with_note(text, note), markup)


@router.callback_query(GwMarkCB.filter(F.action == "remove_yes"))
async def gateway_remove_yes(cb: CallbackQuery, callback_data: GwMarkCB, agent):
    await gw_slot_remove_yes(cb, GwSlotCB(action="remove_yes", slot=_slot_of(callback_data)), agent)


__all__ = ["gateway_remove_ask", "gateway_remove_yes", "gw_slot_remove_ask", "gw_slot_remove_yes"]
