"""Общее кнопок раздела устройств: действия «➕ Устройство» администратора себе — откуда начали."""
from __future__ import annotations

from typing import Final

FROM_MAIN: Final = "add"             # с главной и кнопкой прежнего образца
FROM_LIST: Final = "add_mine"        # из «📱 Мои устройства»: ввод имени и «Отмена» — над списком

__all__ = ["FROM_LIST", "FROM_MAIN"]
