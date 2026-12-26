"""Кнопки «🩺 Здоровье» шлюза и вопроса «🚑 Восстановить»: замер заново, вопрос, его ответы.

Вопрос стоит над тем экраном, откуда спросили (карточка или «Здоровье»), — туда же «Отмена» и исход: экран несёт
кнопка (`val`), а не память диалога.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render import chat
from awgbot.render.gateways import health as words

REPAIR_YES: Final = "repair_yes"            # «да» вопроса; `val` — экран, куда вернуться
BACKS: Final = {kb.CARD: kb.CARD_KIND, kb.HEALTH: kb.HEALTH_KIND}   # откуда спросили → вид его экрана


def refresh(slot: int) -> str:
    """«🔄» — живой замер заново: та же кнопка, что открывает экран."""
    return ui.word(words.REFRESH, kb.at(kb.HEALTH, slot))


def repair(slot: int) -> str:
    return ui.row((words.REPAIR, kb.at(kb.REPAIR, slot, kb.HEALTH)))


def answers(slot: int, back: str) -> str:
    """Опасное слева, «Отмена» справа — на экран, откуда спросили."""
    return ui.row((words.REPAIR, kb.at(REPAIR_YES, slot, back), "danger"), (chat.NO, CancelCB(kind=BACKS[back], ref=slot)))


__all__ = ["BACKS", "REPAIR_YES", "answers", "refresh", "repair"]
