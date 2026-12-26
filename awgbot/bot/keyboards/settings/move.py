"""Подготовка переезда: свой порт и подсеть — ссылками на ввод, «Поднять интерфейс» — рядом. Те же данные подъёма — у
кнопки уведомления «Новое ядро ждёт переезда» (`bot/events/actions`)."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render.settings import move as words

PORT: Final = "port"
SUBNET: Final = "subnet"
GO: Final = "go"


def edit(key: str, shown: str) -> str:
    """Значение строки — ссылкой на свой ввод; `shown` — простой текст."""
    return ui.word(shown, SetCB(sec=terms.MOVE, act="edit", key=key))


def go() -> SetCB:
    """Порт и подсеть кнопка не несёт: их берут из введённого на экране."""
    return SetCB(sec=terms.MOVE, act="do", key=GO)


def go_row() -> str:
    return ui.row((words.GO, go()))


__all__ = ["GO", "PORT", "SUBNET", "edit", "go", "go_row"]
