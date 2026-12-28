"""transit.py — кнопки вопроса «включить или выключить VPN за шлюзом»: ответ несёт то положение, о котором спросили, —
вопрос, оставшийся с прежнего показа, не переставит режим в другую сторону; «Отмена» — на экран VPN за шлюзом."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.render import chat
from awgbot.render.gateways import transit as words

YES: Final = "lan_yes"                   # «да» вопроса; `val` — то же положение, что у вопроса


def answers(slot: int, on: bool) -> str:
    """Выключить — опасное: слева и с предупреждающим видом; «Отмена» справа."""
    back = (chat.NO, CancelCB(kind=kb.VPN_KIND, ref=slot))
    if on:
        return ui.row((words.YES_ON, kb.at(YES, slot, kb.ON)), back)
    return ui.row((words.YES_OFF, kb.at(YES, slot, kb.OFF), "danger"), back)


def other(slot: int) -> str:
    """Назвать другую подсеть — ввод на том же экране."""
    return kb.word(words.OTHER, kb.IN_LAN, slot)


def resolver() -> str:
    """Дверь в «Свой резолвер» настроек."""
    return sections.door(sections.RESOLVER, words.SETTINGS)


__all__ = ["YES", "answers", "other", "resolver"]
