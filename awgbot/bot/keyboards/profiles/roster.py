"""Кнопки списков профилей в тексте экрана: отбор, дверь профиля, листание, «➕ Профиль», «продлить»."""
from __future__ import annotations

from typing import Final, Literal

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.keyboards import common
from awgbot.render.panel import admin as admin_words
from awgbot.render.profiles import roster as words
from awgbot.render.profiles import terms

# имя списка — одно у входа, листания и памяти страниц
Which = Literal["clients", "online", "expiring"]
ALL: Final = "clients"
ONLINE: Final = "online"
EXPIRING: Final = "expiring"
# «➕ Профиль»: действие называет, откуда начали, — туда ведёт «Отмена» мастера; `NEW` — с главной
NEW: Final = "add_client"
NEW_FROM: Final = {ALL: "add_client_all", ONLINE: "add_client_online", EXPIRING: "add_client_expiring"}


def filters(here: Which, everyone: int, online: int, expiring: int) -> str:
    """Отбор; нынешний отмечен, его нажатие читает список заново."""
    return ui.row(*((words.picked(label) if which == here else label, Menu(action=which))
                    for which, label in zip((ALL, ONLINE, EXPIRING), words.filters(everyone, online, expiring))))


def door(profile: int, label: str, *, admin: bool = False) -> str:
    """Имя — дверь в карточку; у профиля администратора карточки нет — в его устройства."""
    return ui.word(label, Menu(action="devices") if admin else ClientCB(action="open", client_id=profile))


def extend(profile: int) -> str:
    """«продлить» из «🟡»: «Отмена» и итог — туда же."""
    return ui.word(terms.EXTEND, ClientCB(action="extend_exp", client_id=profile))


def turns(which: Which, cur: int, total: int) -> str:
    return common.turns(which, 0, cur, total, Menu(action=which))


def add(which: Which, *, first: bool = False) -> str:
    """«➕ Профиль» под списком `which`; `first` — единственное действие пустого списка."""
    cb = Menu(action=NEW_FROM[which])
    return ui.row((admin_words.ADD_PROFILE, cb, "primary") if first else (admin_words.ADD_PROFILE, cb))


__all__ = ["ALL", "EXPIRING", "NEW", "NEW_FROM", "ONLINE", "Which", "add", "door", "extend", "filters", "turns"]
