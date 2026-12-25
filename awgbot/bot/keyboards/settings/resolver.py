"""Решения о своём резолвере: ряды экрана; те же данные — у кнопок предложения при старте (`bot/events/actions`)."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render import notice

NOW: Final = "now"
LATER: Final = "later"
NEVER: Final = "never"


def decide(key: str) -> SetCB:
    return SetCB(sec=terms.RESOLVER, act="do", key=key)


def answers(*, can_move: bool, pending: bool) -> str:
    """`can_move` — переезд можно начать, `pending` — «при переезде» уже решено."""
    return (ui.row((notice.DNS_NOW, decide(NOW)) if can_move else None)
            + ui.row(None if pending else (notice.DNS_LATER, decide(LATER)), (notice.DNS_NEVER, decide(NEVER))))


__all__ = ["LATER", "NEVER", "NOW", "answers", "decide"]
