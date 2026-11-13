"""create.py — часть пакета clients (см. __init__): новый профиль — последний шаг (срок) и приглашение.

Шаги до срока (имя, устройства, трафик) — wizard.py: пакет регистрирует их прямо перед этим,
как прежде. Профиль, его срок и предел трафика заводит одна операция агента (`users.create`) от
`telegram:<номер>` под ключом нажатия; приглашение — по профилю, прочитанному после неё.
Отказ со словами — всплывашкой, диалог жив: срок можно выбрать снова."""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import PeriodCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import drop_message, send_menu
from awgbot.bot.screens import bridge
from awgbot.bot.screens import profiles as pf
from awgbot.bot.texts.refusals.users import unknown_period
from awgbot.common import config
from awgbot.proto.errors import ApiError
from awgbot.render.units import _BYTES_PER_GB
from .card import router

ROLE = "admin"


@router.callback_query(PeriodCB.filter(F.ctx == "create"))
async def add_client_period(cb: CallbackQuery, callback_data: PeriodCB, agent, store, state: FSMContext):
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
        await bridge.show_main(cb.message, store, ROLE)
        return
    if callback_data.kind not in config.PERIOD_CHOICES:
        # тот же перечень видов, что у агента: отказ — заранее, теми же словами
        await cb.answer(ui.toast(unknown_period(callback_data.kind)), show_alert=True)
        return
    try:
        created = await agent.users.create(str(name), int(limit), callback_data.kind,
                                           int(traffic_gb) * _BYTES_PER_GB)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)   # диалог жив: срок можно выбрать снова
        return
    await state.clear()
    found = await pf.profile(agent, int(created.profile.id))
    await cb.answer()
    await drop_message(cb, store)
    if found is None:                                  # профиль сняли сразу после создания — приглашать некого
        await bridge.show_main(cb.message, store, ROLE)
        return
    await _invite_menu(cb.message, store, found, created.invite.code, new=True)


async def _invite_menu(message: Message, store, found: pf.Profile, code: str, *, new: bool) -> None:
    """Приглашение одним сообщением-меню: текст для пересылки, черта, сводка
    профиля; кнопки отправки и копирования несут только текст приглашения,
    выходы — в карточку и на главную (сообщение при этом перерисовывается)."""
    bot = await pf.bot_name(message.bot)
    link = f"https://t.me/{bot}?start={code}"
    await send_menu(message, store, texts.invite_screen(link, found, new=new),
                    kb.invite_menu(texts.invite_plain(link), link, found.id))


__all__ = ["_invite_menu", "add_client_period"]
