"""route.py — пути гайда: варианты подключения, куда ведёт последний шаг установки, выход в меню роли.

Вариант подключения едет в кнопках шагов (`GuideCB.guide`), а не в памяти диалога: шаг переживает перезапуск. После
iPhone / iPad — `connect_apple` (в конце — «🎛 VPN в шторку»); Mac — не iOS, шторки у него нет. Выбор готового
устройства ведёт в обычный вариант и после iPhone / iPad: так было всегда. Номер варианта (`ref_of`) — для экрана
реестра: «✖️ Отмена» приглашения к имени возвращает на тот же вариант."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import FriendCB, Menu

CONNECT: Final = "connect"
CONNECT_APPLE: Final = "connect_apple"
TOGGLE: Final = "toggle"
VARIANTS: Final = (CONNECT, CONNECT_APPLE)
PLATFORMS: Final = ("apple", "android", "windows", "mac")
NEXT: Final = {"apple": CONNECT_APPLE, "android": CONNECT, "windows": CONNECT, "mac": CONNECT}
INSTALLED: Final = {"android": 0}                   # шаг с «✅ Установил» — сразу к подключению
PICK: Final = "gen_guide"                           # действие кнопки устройства в выборе


def ref_of(variant: str) -> int:
    return VARIANTS.index(variant) if variant in VARIANTS else 0


def variant_of(ref: int) -> str:
    return VARIANTS[ref] if 0 <= ref < len(VARIANTS) else CONNECT


def menu(guest: bool) -> ui.Cb:
    """Главная роли: у гостя своя."""
    return FriendCB(action="refresh") if guest else Menu(action="main")


def to_menu(guest: bool) -> ui.Button:
    return ui.to_menu(menu(guest))


__all__ = ["CONNECT", "CONNECT_APPLE", "INSTALLED", "NEXT", "PICK", "PLATFORMS", "TOGGLE", "VARIANTS", "menu",
           "ref_of", "to_menu", "variant_of"]
