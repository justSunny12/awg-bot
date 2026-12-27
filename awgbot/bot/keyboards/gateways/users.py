"""Кнопки «👥 Кому доступен РФ-доступ»: слово у профиля, ряд «всем», листание, «➕ Профиль» пустого списка.

Кнопка несёт то, чего хотят (`ON` / `OFF`), а не «переключить»: второе касание того же слова пишет то же и не
возвращает как было. «Запретить всем» — с вопросом: разрешения снимаются разом, и кому они были выданы, нигде не остаётся.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, Menu, SetCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.profiles.roster import NEW
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.render import chat
from awgbot.render.gateways import users as words
from awgbot.render.panel import admin as panel

KIND: Final = sections.kind(kb.USERS)
EVERY: Final = "all"                     # своё действие раздела над всеми профилями списка; иначе ключ — номер профиля
DENY_ALL: Final = "all!"                 # «да» вопроса перед «Запретить всем»: без открытого вопроса — устаревшая


def verb(profile: int, allowed: bool) -> str:
    """Слово строки профиля: разрешённому — «запретить», прочим — «разрешить»."""
    if allowed:
        return ui.word(words.DENY, kb.do(kb.USERS, str(profile), kb.OFF))
    return ui.word(words.ALLOW, kb.do(kb.USERS, str(profile), kb.ON))


def every(can_on: bool, can_off: bool) -> str:
    """Ряд «всем»: только то, что что-то изменит."""
    return ui.row((words.ALL_ON, kb.do(kb.USERS, EVERY, kb.ON)) if can_on else None,
                  (words.ALL_OFF, kb.do(kb.USERS, EVERY, kb.OFF)) if can_off else None)


def ask_deny() -> str:
    """Опасное слева, «Отмена» справа."""
    return ui.row((words.DENY_YES, kb.do(kb.USERS, DENY_ALL, kb.OFF), "danger"), (chat.NO, CancelCB(kind=KIND)))


def turns(cur: int, total: int) -> str:
    return common.turns(kb.USERS, 0, cur, total, SetCB(sec=kb.USERS))


def add() -> str:
    """«➕ Профиль» — единственное действие, когда разрешать некому."""
    return ui.row((panel.ADD_PROFILE, Menu(action=NEW), "primary"))


__all__ = ["DENY_ALL", "EVERY", "KIND", "add", "ask_deny", "every", "turns", "verb"]
