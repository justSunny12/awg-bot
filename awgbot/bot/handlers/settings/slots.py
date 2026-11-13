"""slots.py — экран «🛰 Шлюзы» и слоты шлюзов.

Карточка слота и её действия — над клиентом агента (slotcards, регистрируются импортом отсюда, на
прежнем месте роутера настроек). Здесь — то, что ещё строит прежний слой: экран «🛰 Шлюзы» (состояние
РФ-доступа, списки доменов и переключение у модуля маршрутизации, его на проводе боту нет), выбор
машины для нового слота, тумблер автопереключения и «✏️ Изменить» слота для реестра экранов вне
события.
"""

from __future__ import annotations

import logging
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import GwSlotCB
from awgbot.common import settings
from awgbot.domain.services import ServiceError
from awgbot.infra.routing import RoutingError
from awgbot.bot.handlers.common import call, edit, card_from_main

log = logging.getLogger("awgbot.handlers.settings")
from ._router import router
from .render import _render, gateways_screen
from .slotcards import (_render_card, _remove_ask, gateway_label_received, gateway_lan_received,  # noqa: F401 — регистрация и прежние имена
                        gateway_remove_ask, gateway_remove_yes, gw_slot_card, gw_slot_edit, gw_slot_label,
                        gw_slot_lan, gw_slot_lan_ask, gw_slot_lan_yes, gw_slot_name, gw_slot_ping, gw_slot_pref,
                        gw_slot_remove_ask, gw_slot_remove_yes, gw_slot_router, gw_slot_smb_ask, gw_slot_smb_yes,
                        gw_slot_switch_ask, gw_slot_switch_yes)

# ── слоты шлюзов ───────────────────────────────

# отказы прежнего слоя на действиях слота, которые ещё идут мостом (slotbridge): слова — в самом
# исключении; снятие слота отказывает и отказом перекладки трафика на другой слот
REFUSED = (ServiceError,)
REMOVE_REFUSED = (ServiceError, RoutingError)


async def _render_list(cb: CallbackQuery, services) -> None:
    await edit(cb, *await gateways_screen(services))


@router.callback_query(GwSlotCB.filter(F.action == "list"))
async def gw_slot_list(cb: CallbackQuery, services, state: FSMContext):
    await state.clear()
    card_from_main(cb.message.chat.id, False)      # с «Шлюзов» «Назад» карточки ведёт сюда
    await _render_list(cb, services)
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "add"))
async def gw_slot_add(cb: CallbackQuery, services):
    await cb.answer()
    await _render(cb, "rt_gw", services)


@router.callback_query(GwSlotCB.filter(F.action == "failover"))
async def gw_slot_failover(cb: CallbackQuery, services):
    key = "app.routing.failover.enabled"
    try:
        await call(settings.set_value, key, not settings.get_bool(key, True))
    except settings.SettingsWriteError as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await _render_list(cb, services)
    await cb.answer("Автопереключение " + ("включено" if settings.get_bool(key, True) else "выключено"))


# «↔️ Связь подсетей» (peer_ask, peer_yes) — снята: связь подсетей стала частью
# VPN-транзита. Кнопки прежних сообщений падают в обработчик устаревших (stale).


async def gateway_edit_screen(services, slot: int):
    """(текст, клавиатура) подэкрана «✏️ Изменить» слота — для реестра экранов вне события."""
    try:
        st = await call(services.gateway_screen_state, slot, lazy_ping=False)
    except ServiceError:
        return None
    return texts.gateway_edit_text(st), kb.gateway_edit_kb(st, two_slots=len(st["states"]) > 1)
