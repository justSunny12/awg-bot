"""Общее кнопок раздела устройств: вид карточки, «Отмена» слоя над ней и «➕ Устройство» администратора себе — откуда
начали."""
from __future__ import annotations

from typing import Final

from awgbot.bot.callbacks import CancelCB
from awgbot.render import chat

CARD: Final = "dev"                  # вид карточки в реестре экранов
FROM_MAIN: Final = "add"             # с главной и кнопкой прежнего образца
FROM_LIST: Final = "add_mine"        # из «📱 Мои устройства»: ввод имени и «Отмена» — над списком


def cancel(device: int) -> tuple[str, CancelCB]:
    """Карточка без слоя, диалог закрыт."""
    return chat.NO, CancelCB(kind=CARD, ref=device)


__all__ = ["CARD", "FROM_LIST", "FROM_MAIN", "cancel"]
