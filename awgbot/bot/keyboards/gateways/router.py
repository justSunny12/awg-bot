"""router.py — вкладки «🛜 Настройка роутера»: MikroTik и OpenWrt одним рядом, нынешняя с точкой.

Вкладка несёт адрес шлюза, который он уже назвал: переключение рисует те же команды другим рецептом и шлюз второй раз
не спрашивает. Адреса нет — вкладка без него, и переключение спросит снова: вдруг шлюз уже знает.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import router as words

MT: Final = "mt"
OW: Final = "ow"
TABS: Final = ((MT, words.MIKROTIK), (OW, words.OPENWRT))
CARRIED: Final = "."                     # между вкладкой и адресом в данных кнопки


def tabs(slot: int, now: str, addr: str) -> str:
    """`now` — нынешняя вкладка; `addr` — адрес шлюза, пусто — не узнан."""
    return ui.row(*((words.tab(label, name == now), kb.at(kb.ROUTER, slot, f"{name}{CARRIED}{addr}" if addr else name))
                    for name, label in TABS))


__all__ = ["CARRIED", "MT", "OW", "TABS", "tabs"]
