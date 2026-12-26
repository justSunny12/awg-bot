"""Кнопки «💾 Бэкапы»: копия сейчас, имя шлюза — дверь на карточку его слота."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render.settings import backup as words

def make_now() -> str:
    return ui.row((words.MAKE_NOW, SetCB(sec=terms.BACKUPS, act="do", key=terms.BACKUP_NOW)))


def gateway(name: str, slot: int) -> str:
    return ui.word(name, GwSlotCB(action="card", slot=slot))


__all__ = ["gateway", "make_now"]
