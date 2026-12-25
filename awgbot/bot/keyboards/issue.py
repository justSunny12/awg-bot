"""Ряд выдачи конфига — общий у ролей: «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (одно устройство — сразу выдача, иначе
выбор), тот же ряд одного устройства (карточка, уведомление о новом устройстве), выбор устройства под выдачу, диалог
устройства, добавленного не ботом, и выход под выданным содержимым.

Выбор листается (`SCREEN` — имя списка у листания): кнопка листания несёт колбэк нажатой кнопки, и тот же обработчик
рисует выбор с запомненной страницы. Ряды собирает `keyboards/device_row`, порядок — его же. Кнопку устройства и выход
называет раздел: у держателя они свои.

Ряд держателя строит его раздел сам — у него свои данные кнопок (`FriendCB`), подписи те же (`render/issue`)."""
from __future__ import annotations

from typing import Callable, Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DelDeviceCB, DeviceCB, HelpCB, Menu
from awgbot.bot.keyboards.device_row import Row
from awgbot.render import issue as words
from awgbot.render.devices import terms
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


def menu_row() -> list[ui.Button]:
    return [*menu_pairs()]


def device_row(device: int) -> list[ui.Button]:
    """Ряд выдачи одного устройства."""
    return [(_LABELS[a], DeviceCB(action=a, device_id=device)) for a in ACTIONS]


def finisher(menu: ui.Cb, *, guide: bool) -> InlineKeyboardMarkup:
    """Выход под выданным содержимым — на главную `menu`; `guide` — у кого есть гайд: он откроется ниже ключа."""
    return ui.rows((HELP, HelpCB(platform=BELOW)) if guide else None, ui.home(menu))


def pick(rows: Sequence[Row], button: Callable[[int], ui.Cb], *, render: str, page: int,
         exit_: ui.Button) -> InlineKeyboardMarkup:
    """Выбор устройства под выдачу: по кнопке на устройство (`button` — её данные), листание, выход последним рядом.
    `render` — колбэк, который рисует этот экран (у листания — «назад» на него же)."""
    return ui.rows(*ui.paged(rows, page, static=1, screen=SCREEN, ref=0, back=render,
                             button=lambda _i, r: (r.label, button(r.device))), exit_)


def unmanaged(device: int, menu: ui.Cb) -> InlineKeyboardMarkup:
    """Выдача устройству без ключа: удалить или в меню (пришли с главной) — рядами, не рядом."""
    return ui.rows((terms.DELETE, DelDeviceCB(device_id=device, stage="ask")), ui.to_menu(menu))


__all__ = ["ACTIONS", "BELOW", "SCREEN", "device_row", "finisher", "kind", "menu_row", "pick", "unmanaged"]
