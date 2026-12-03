"""Клавиатуры выдачи конфига: выбор устройства под выдачу и диалог устройства, добавленного не ботом.

Выбор листается (`SCREEN` — имя списка у листания): кнопка листания несёт колбэк нажатой кнопки, и тот же обработчик
рисует выбор с запомненной страницы. Подписи устройств — те же ряды, что у списков (`keyboards/device_row`)."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DelDeviceCB, DeviceCB, Menu
from awgbot.bot.keyboards.device_row import Row
from awgbot.render.devices import terms

SCREEN: Final = "pick"                    # имя списка выбора у листания


def pick_device(rows: Sequence[Row], action: str, *, render: str, page: int, exit_: ui.Button) -> InlineKeyboardMarkup:
    """Выбор устройства под выдачу `action`: по кнопке на устройство, листание, выход последним рядом. `render` —
    колбэк, который рисует этот экран (у листания — «назад» на него же)."""
    return ui.rows(
        *ui.paged(rows, page, static=1, screen=SCREEN, ref=0, back=render,
                  button=lambda _i, r: (r.label, DeviceCB(action=action, device_id=r.device))),
        exit_)


def unmanaged_device_dialog(device: int) -> InlineKeyboardMarkup:
    """Выдача устройству без ключа: удалить или в меню (пришли с главной) — рядами, не рядом."""
    return ui.rows((terms.DELETE, DelDeviceCB(device_id=device, stage="ask")), ui.to_menu(Menu(action="main")))


__all__ = ["SCREEN", "pick_device", "unmanaged_device_dialog"]
