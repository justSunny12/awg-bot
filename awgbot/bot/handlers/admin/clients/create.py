"""create.py — часть пакета clients (см. __init__): новый профиль — последний шаг (срок) и приглашение.

Шаги до срока (имя, устройства, трафик) — wizard.py: пакет регистрирует их прямо перед этим,
как прежде. Профиль, его срок и предел трафика заводит прежний слой одной записью (три модуля
агента), поэтому шаг срока остаётся на нём."""
from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot.callbacks import PeriodCB
from awgbot.bot.handlers.common import call, send_menu, drop_message
from awgbot.domain.services import BYTES_PER_GB, ServiceError
from awgbot.bot.handlers.admin.panel import _return_panel, _bot
from .card import router


@router.callback_query(PeriodCB.filter(F.ctx == "create"))
async def add_client_period(cb: CallbackQuery, callback_data: PeriodCB, services, state: FSMContext):
    data = await state.get_data()
    name = data.get("name")
    limit = data.get("limit")
    traffic_gb = data.get("traffic_gb")
    if not name or limit is None or traffic_gb is None:  # limit/traffic=0 валидны
        await state.clear()
        await cb.answer("Диалог устарел — открой создание профиля заново", show_alert=True)
        try:
            await cb.message.edit_reply_markup(reply_markup=None)
        except Exception:                              # noqa: BLE001
            pass
        await _return_panel(cb.message, services)
        return
    try:
        created = await call(services.create_client, name, int(limit), callback_data.kind,
                             int(traffic_gb) * BYTES_PER_GB)
    except ServiceError as e:
        await cb.answer(ui.toast(e), show_alert=True)   # диалог жив: срок можно выбрать снова
        return
    await state.clear()
    client = await call(services.db.get_client, created.client_id)
    await cb.answer()
    await drop_message(cb, services)
    await _invite_menu(cb.message, services, client, created.invite_code, new=True)


async def _invite_menu(message: Message, services, client, code: str, *, new: bool) -> None:
    """Приглашение одним сообщением-меню: текст для пересылки, черта, сводка
    профиля; кнопки отправки и копирования несут только текст приглашения,
    выходы — в карточку и на главную (сообщение при этом перерисовывается)."""
    bot = _bot(services) or (await message.bot.me()).username
    link = f"https://t.me/{bot}?start={code}"
    await send_menu(message, services, texts.invite_screen(link, client, new=new),
                    kb.invite_menu(texts.invite_plain(link), link, client.id))
