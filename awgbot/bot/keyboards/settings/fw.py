"""fw.py — кнопки «🛡 SSH-доступ» в тексте экрана: «убрать» у адреса (номер — по полному списку, метка — от самого адреса:
номер один сменит хозяина, стоит списку сдвинуться), листание списка и «➕ Адрес» одним рядом под ним."""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.settings.model import Setting
from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.settings import terms
from awgbot.render.settings import fw as words

DEL: Final = "del"                       # действие «убрать адрес»; данные — «<номер>.<метка>»


def remove(n: int, entry: str) -> str:
    return ui.word(words.REMOVE, SetCB(sec=terms.SSH, act="do", key=DEL, val=f"{n}.{common.entry_tag(entry)}"))


def removing(val: str) -> tuple[int, str]:
    """Номер и метка из данных «убрать»; не по форме — номер -1: такой записи нет ни в каком списке."""
    at, _, tag = val.partition(".")
    return (int(at) if at.isdigit() else -1), tag


def under(s: Setting[Any], cur: int, total: int) -> str:
    """Под списком: листание и «➕ Адрес» поля `s` — одним рядом."""
    add = (words.ADD, SetCB(sec=terms.SSH, act="edit", key=s.key))
    return common.turns(terms.SSH, 0, cur, total, SetCB(sec=terms.SSH), add)


__all__ = ["DEL", "remove", "removing", "under"]
