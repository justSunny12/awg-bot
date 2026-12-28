"""Панель под сообщением-местом: один ряд разделов роли, текущий отмечен.

Состав — по роли и по признаку `gateways` — быть ли «🛰» у администратора: есть шлюз или доступ через шлюзы развёрнут
(`bot/gateways/present.py`). Нет ни того, ни другого — доступ разворачивают из «Настроек», и экран шлюзов стоит под ними;
незнакомцу панели нет. Данные пунктов — прежние входы в разделы.
Нажатие текущего раздела в его корне — тихий ответ (`HERE`): правку тем же экраном Telegram отвергает.
Шаги пути над экраном (`steps`) — те же разделы и те же данные.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import FriendCB, Menu, SetCB
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.render import bar as words
from awgbot.render.panel import admin as admin_words
from awgbot.render.panel import client as client_words
from awgbot.render.textfmt.fit import Step

Section = Literal["home", "profiles", "gateways", "settings", "subscription", "devices"]
HERE: Final = Menu(action="here")


@dataclass(frozen=True)
class _Item:
    section: Section
    label: str
    to: CallbackData
    word: bool = False                  # слово при значке, пока пунктов не больше трёх


_GATEWAYS: Final = _Item("gateways", admin_words.GATEWAYS, SetCB(sec="rt"))
_ITEMS: Final[dict[str, tuple[_Item, ...]]] = {
    ADMIN: (_Item("home", words.HOME, Menu(action="main")),
            _Item("profiles", admin_words.PROFILES, Menu(action="clients"), word=True),
            _GATEWAYS,
            _Item("settings", admin_words.SETTINGS, SetCB(sec="root"))),
    CLIENT: (_Item("home", words.HOME, Menu(action="main")),
             _Item("subscription", client_words.SUBSCRIPTION, Menu(action="info"), word=True),
             _Item("devices", client_words.DEVICES, Menu(action="devices"))),
    INVITED: (_Item("home", words.HOME, FriendCB(action="refresh")),
              _Item("devices", client_words.DEVICES, FriendCB(action="list"), word=True)),
}


def bar(role: str | None, section: Section, *, gateways: bool, at_root: bool) -> InlineKeyboardMarkup | None:
    """Панель роли `role` под экраном раздела `section` (раздел, с чьего корня начинается путь);
    `at_root` — экран и есть корень раздела. Роли без панели — `None`; раздела у роли нет — `ValueError`."""
    items = _ITEMS.get(role or "")
    if items is None:
        return None
    if not gateways:
        items = tuple(i for i in items if i is not _GATEWAYS)
        if section == "gateways" and role == ADMIN:   # без вкладки экран шлюзов стоит под «Настройками», не в корне
            section, at_root = "settings", False
    if section not in {i.section for i in items}:
        raise ValueError(f"bar: {role} has no section {section!r}")
    bare = len(items) > 3
    return ui.rows([(words.item(i.label, word=i.word and not bare, here=i.section == section),
                     HERE if i.section == section and at_root else i.to) for i in items])


def steps(role: str, *sections: Section) -> tuple[Step, ...]:
    """Начало пути: корень раздела, отмеченного в панели; `sections` не названы — главная роли. Главной над другим
    разделом в пути нет: она — соседний пункт той же панели."""
    items = {i.section: i for i in _ITEMS[role]}
    return tuple(Step(words.MAIN if s == "home" else words.name(items[s].label), items[s].to.pack())
                 for s in sections or ("home",))


__all__ = ["HERE", "Section", "bar", "steps"]
