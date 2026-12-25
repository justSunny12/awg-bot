"""targets.py — кнопки экрана «📢 Объявление» в его тексте: тумблер продления, имя профиля — отметка, «Все», «➡️ Продолжить»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.broadcast.terms import HERE
from awgbot.render import toggle
from awgbot.render.broadcast import targets as words

SCREEN: Final = "bctargets"          # имя списка у листания


def ext(on: bool) -> str:
    return ui.word(toggle.TURN_OFF if on else toggle.TURN_ON, BroadcastCB(action="ext"))


def entry(profile: int, name: str, on: bool) -> str:
    return ui.word(words.entry(on, name), BroadcastCB(action="tgl", ref=profile))


def turns(cur: int, total: int) -> str:
    return common.turns(SCREEN, 0, cur, total, HERE)


def actions(selected: int, every: bool) -> str:
    """`every` — отмечены все: та же кнопка снимает."""
    return (ui.row((words.entry(every, words.ALL), BroadcastCB(action="all")))
            + ui.row((words.following(selected), BroadcastCB(action="next"), "primary")))


__all__ = ["SCREEN", "actions", "entry", "ext", "turns"]
