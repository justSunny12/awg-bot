"""Ряд выдачи конфига — общий у ролей: «🔗 Ссылка / 🔳 QR / 📄 Файл» главной пользователя (одно устройство — сразу выдача,
иначе выбор), тот же ряд одного устройства (карточка, уведомление о новом устройстве) и выход под выданным содержимым.
`SCREEN` — имя списка выбора у листания; сам выбор рисует раздел.

Ряд держателя строит его раздел сам — у него свои данные кнопок (`FriendCB`), подписи те же (`render/issue`)."""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, HelpCB, Menu
from awgbot.render import issue as words
from awgbot.render.panel.client import HELP

BELOW: Final = "below"                                      # гайд новым сообщением: ключ над ним остаётся
SCREEN: Final = "pick"                                      # имя списка выбора у листания
ACTIONS: Final = ("gen_link", "gen_qr", "gen_file")         # действия кнопок выдачи, по порядку ряда
_LABELS: Final = dict(zip(ACTIONS, (words.LINK, words.QR, words.FILE)))


def kind(action: str) -> str:
    """«gen_link» → «link»: вид выдачи по действию кнопки."""
    if action not in ACTIONS:
        raise ValueError(action)
    return action[len("gen_"):]


def menu_pairs() -> list[tuple[str, ui.Cb]]:
    """Ряд выдачи главной: своим устройствам."""
    return [(_LABELS[a], Menu(action=a)) for a in ACTIONS]


def device_row(device: int) -> list[tuple[str, ui.Cb]]:
    """Ряд выдачи одного устройства."""
    return [(_LABELS[a], DeviceCB(action=a, device_id=device)) for a in ACTIONS]


def finisher(menu: ui.Cb, *, guide: bool) -> InlineKeyboardMarkup:
    """Выход под выданным содержимым — на главную `menu`; `guide` — у кого есть гайд: он откроется ниже ключа."""
    return ui.rows((HELP, HelpCB(platform=BELOW)) if guide else None, ui.home(menu))


__all__ = ["ACTIONS", "BELOW", "SCREEN", "device_row", "finisher", "kind", "menu_pairs"]
