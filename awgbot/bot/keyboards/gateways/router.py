"""router.py — кнопки под командами роутеру: «Готово» — на экран VPN за шлюзом, сразу после включения режима — и «Отмена»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render import chat
from awgbot.render.gateways import router as words

UNDO: Final = "lan_undo"                 # «Отмена»: выключить режим; `val` — `NET`, когда с ним записана и подсеть
NET: Final = "net"


def answers(slot: int, undo: str | None) -> str:
    """`undo` — что несёт «Отмена»; `None` — её нет."""
    return ui.row((words.READY, kb.at(kb.VPN, slot)), None if undo is None else (chat.NO, kb.at(UNDO, slot, undo)))


__all__ = ["NET", "UNDO", "answers"]
