"""Клавиатура устройств профиля у администратора: устройства (шлюзы вверху), листание со своей страницей у
каждого профиля, «➕ Устройство» и «⬅️ Назад» в карточку профиля."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards import device_row
from awgbot.render.devices import terms

SCREEN: Final = "clidevs"            # имя списка у листания и памяти страниц; параметр — номер профиля


def of_profile(profile: int, rows: Sequence[device_row.Row], page: int) -> InlineKeyboardMarkup:
    return ui.rows(
        *ui.paged(device_row.ordered(rows), page, static=1, screen=SCREEN, ref=profile,
                  back=ClientCB(action="devices", client_id=profile).pack(),
                  button=lambda _i, r: device_row.button(r)),
        [(terms.ADD, ClientCB(action="add_device", client_id=profile)),
         ui.back(ClientCB(action="open", client_id=profile))])


__all__ = ["SCREEN", "of_profile"]
