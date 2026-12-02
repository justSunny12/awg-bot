"""Кнопки устройств в списках (карточка профиля, устройства профиля): шлюзы — всегда вверху, подпись — от
`render/device_label`, нажатие — карточка устройства."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from awgbot.bot.callbacks import DeviceCB


@dataclass(frozen=True)
class Row:
    device: int
    label: str
    gateway: bool


def ordered(rows: Iterable[Row]) -> list[Row]:
    """Шлюзы — вверху; прочий порядок — как пришёл."""
    return sorted(rows, key=lambda r: 0 if r.gateway else 1)


def button(row: Row) -> tuple[str, DeviceCB]:
    return row.label, DeviceCB(action="open", device_id=row.device)


__all__ = ["Row", "button", "ordered"]
