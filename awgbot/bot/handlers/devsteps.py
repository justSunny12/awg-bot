"""devsteps.py — шаги диалогов устройства, одинаковые у ролей, над клиентом агента: блокировка и
разблокировка своей кнопкой, удаление держателем.

Роли различаются только тем, какое устройство нашлось, и карточкой, которую рисуют после, — они
приходят аргументами. Что сказать второй стороне (владельцу, держателю), решает и говорит событием
агент: кто нажал, он знает по актору. Отказ со словами — всплывашкой словами реестра отказов; без
слов — наверх, как прежде. Те же шаги прежним слоем — в handlers/devcore.py (их ещё зовут экраны
гостя-держателя).
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram.types import CallbackQuery

from awgbot.agent.blocks.model import reasons_of
from awgbot.agent.devices.model import NO_DEVICE
from awgbot.bot import ui
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit
from awgbot.bot.screens import devices as dv
from awgbot.proto.errors import ApiError

Card = Callable[[int], Awaitable[Any]]


async def _redraw(cb: CallbackQuery, card: Card, device: int) -> bool:
    """Карточка после действия на месте сообщения; устройства уже нет — всплывашка, False."""
    parts = await card(device)
    if parts is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return False
    await edit(cb, *parts)
    return True


async def block_device(cb: CallbackQuery, agent: Any, device: int, card: Card) -> None:
    """Своя блокировка (причина `user`); card(номер) → (текст, клавиатура) карточки или None."""
    try:
        await agent.blocks.device_block(device, "user", True)
    except ApiError as e:
        if dv.gone(e):
            await cb.answer(ui.Toast.no_device, show_alert=True)
            return
        raise
    if await _redraw(cb, card, device):
        await cb.answer("Заблокировано")


async def unblock_device(cb: CallbackQuery, agent: Any, dev: dv.DeviceView, card: Card) -> None:
    """Снимает ТОЛЬКО свою причину `user`; причины администратора остаются."""
    if "user" not in _reasons(dev):
        await cb.answer("Ты не блокировал это устройство", show_alert=True)
        return
    try:
        await agent.blocks.device_unblock(dev.id, "user", True)
    except ApiError as e:
        if dv.gone(e):
            await cb.answer(ui.Toast.no_device, show_alert=True)
            return
        raise
    if await _redraw(cb, card, dev.id):
        await cb.answer(ui.Toast.unblocked)


def _reasons(dev: dv.DeviceView) -> list[str]:
    return list(reasons_of(int(dev.block_reason)))


async def remove(cb: CallbackQuery, agent: Any, device: int) -> bool:
    """Снять устройство; второй стороне скажет агент. Устройства уже нет — как снятое (так
    считала и прежняя обёртка); оно уже не этого человека — «устройства нет». False — отказ
    (ответ дан)."""
    try:
        await agent.devices.remove(device, notify=True)
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == NO_DEVICE:
            return True
        if dv.gone(e):
            await cb.answer(ui.Toast.no_device, show_alert=True)
            return False
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return False
    return True


async def delete_by_holder(cb: CallbackQuery, agent: Any, device: int) -> bool:
    """Держатель удалил переданное устройство сам: владельцу с местами скажет агент; итог роль
    показывает первой строкой своего экрана. False — отказ (ответ дан)."""
    if not await remove(cb, agent, device):
        return False
    await cb.answer()
    return True


__all__ = ["block_device", "delete_by_holder", "remove", "unblock_device"]
