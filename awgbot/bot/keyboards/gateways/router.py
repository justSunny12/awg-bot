"""router.py — кнопки команд роутеру: вкладки MikroTik и OpenWrt одним рядом, нынешняя с точкой, под ними — «Готово» и,
сразу после включения режима, «Отмена».

Вкладка несёт адрес шлюза, который он уже назвал: переключение рисует те же команды другим рецептом и шлюз второй раз
не спрашивает. Адреса нет — вкладка без него, и переключение спросит снова: вдруг шлюз уже знает. Действие вкладки помнит,
откуда команды открыты (`terms.ROUTER`, `ROUTER_ON`, `ROUTER_NET`).
"""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render import chat
from awgbot.render.gateways import router as words

MT: Final = "mt"
OW: Final = "ow"
TABS: Final = ((MT, words.MIKROTIK), (OW, words.OPENWRT))
CARRIED: Final = "."                     # между вкладкой и адресом в данных кнопки
UNDO: Final = "lan_undo"                 # «Отмена»: выключить режим; `val` — откуда (`ROUTER_ON`, `ROUTER_NET`)
OPENS: Final = (kb.ROUTER, kb.ROUTER_ON, kb.ROUTER_NET)


def answers(slot: int, action: str, now: str, addr: str) -> InlineKeyboardMarkup:
    """`action` — откуда открыты команды; `now` — нынешняя вкладка; `addr` — адрес шлюза, пусто — не узнан."""
    tabs = [(words.tab(label, name == now), kb.at(action, slot, f"{name}{CARRIED}{addr}" if addr else name)) for name, label in TABS]
    undo = None if action == kb.ROUTER else (chat.NO, kb.at(UNDO, slot, action))
    return ui.rows(list(tabs), [(words.READY, kb.at(kb.VPN, slot)), undo])


__all__ = ["CARRIED", "MT", "OPENS", "OW", "TABS", "UNDO", "answers"]
