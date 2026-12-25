"""Общее кнопок раздела профилей: вид карточки, цель кнопок блокировки, «➕ Устройство» и «Отмена» слоя над карточкой."""
from __future__ import annotations

from typing import Final

from awgbot.bot.callbacks import CancelCB, ClientCB
from awgbot.render import chat
from awgbot.render.devices import terms as device_terms

CARD: Final = "cl"                      # вид карточки в реестре экранов
MAIN: Final = "main"                    # вид главной
TARGET: Final = "cli"                   # цель кнопок блокировки — профиль


def add_device(profile: int) -> tuple[str, ClientCB]:
    return device_terms.ADD, ClientCB(action="add_device", client_id=profile)


def cancel(profile: int) -> tuple[str, CancelCB]:
    """Карточка без слоя."""
    return chat.NO, CancelCB(kind=CARD, ref=profile)


__all__ = ["CARD", "MAIN", "TARGET", "add_device", "cancel"]
