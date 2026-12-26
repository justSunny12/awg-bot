"""switch.py — ответы вопроса «▶️ Переключить трафик на …?».

Откуда спросили, несёт кнопка (`val`), а не память диалога: «да» возвращает туда же, «Отмена» — на экран, над которым
стоит вопрос. Переключение на молчащий шлюз — опасное: кнопка красная.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render import chat
from awgbot.render.gateways import switch as words

YES: Final = "switch_yes"                  # «да» вопроса; `val` — тот же, что у вопроса


def answers(slot: int, val: str, back: tuple[str, int], danger: bool) -> str:
    """«▶️ Переключить» слева, «Отмена» справа — на экран под вопросом (`back` — его вид и параметр)."""
    yes = kb.at(YES, slot, val)
    return ui.row((words.SWITCH, yes, "danger") if danger else (words.SWITCH, yes),
                  (chat.NO, CancelCB(kind=back[0], ref=back[1])))


__all__ = ["YES", "answers"]
