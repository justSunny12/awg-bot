"""Кнопки «👥 Кому доступен РФ-доступ»: слово у профиля, ряд «всем», листание, «➕ Профиль» пустого списка.

Кнопка несёт то, чего хотят (`ON` / `OFF`), а не «переключить»: второе касание того же слова пишет то же и не
возвращает как было.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import Menu, SetCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.profiles.roster import NEW
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.render.gateways import users as words
from awgbot.render.panel import admin as panel

KIND: Final = sections.kind(kb.USERS)
EVERY: Final = "all"                     # своё действие раздела над всеми профилями списка; иначе ключ — номер профиля


def verb(profile: int, allowed: bool) -> str:
    """Слово строки профиля: разрешённому — «запретить», прочим — «разрешить»."""
    if allowed:
        return ui.word(words.DENY, kb.do(kb.USERS, str(profile), kb.OFF))
    return ui.word(words.ALLOW, kb.do(kb.USERS, str(profile), kb.ON))


def every(can_on: bool, can_off: bool) -> str:
    """Ряд «всем»: только то, что что-то изменит."""
    return ui.row((words.ALL_ON, kb.do(kb.USERS, EVERY, kb.ON)) if can_on else None,
                  (words.ALL_OFF, kb.do(kb.USERS, EVERY, kb.OFF)) if can_off else None)


def turns(cur: int, total: int) -> str:
    return common.turns(kb.USERS, 0, cur, total, SetCB(sec=kb.USERS))


def add() -> str:
    """«➕ Профиль» — единственное действие, когда разрешать некому."""
    return ui.row((panel.ADD_PROFILE, Menu(action=NEW), "primary"))


__all__ = ["EVERY", "KIND", "add", "every", "turns", "verb"]
