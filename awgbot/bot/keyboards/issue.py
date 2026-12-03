"""Ряд выдачи конфига — общий у ролей: «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (одно устройство — сразу выдача, иначе
выбор), тот же ряд одного устройства (карточка, уведомление о новом устройстве) и выход под выданным содержимым.

Ряд держателя строит его раздел сам — у него свои данные кнопок (`FriendCB`), подписи те же (`render/issue`)."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, Menu
from awgbot.bot.keyboards import common
from awgbot.render import issue as words

ACTIONS: Final = ("gen_link", "gen_qr", "gen_file")         # действия кнопок выдачи, по порядку ряда
_LABELS: Final = dict(zip(ACTIONS, (words.LINK, words.QR, words.FILE)))


def kind(action: str) -> str:
    """«gen_link» → «link»: вид выдачи по действию кнопки."""
    if action not in ACTIONS:
        raise ValueError(action)
    return action[len("gen_"):]


def menu_row() -> list[ui.Button]:
    """Ряд выдачи главной: своим устройствам."""
    return [(_LABELS[a], Menu(action=a)) for a in ACTIONS]


def device_row(device: int) -> list[ui.Button]:
    """Ряд выдачи одного устройства."""
    return [(_LABELS[a], DeviceCB(action=a, device_id=device)) for a in ACTIONS]


def finisher() -> InlineKeyboardMarkup:
    """Выход под выданным содержимым — «⬅️ В меню»."""
    return common.to_menu()


__all__ = ["ACTIONS", "device_row", "finisher", "kind", "menu_row"]
