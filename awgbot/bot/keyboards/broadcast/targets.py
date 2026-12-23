"""Клавиатура адресатов объявления: тумблер продления, «Все профили» по правилу массового выбора (☑️ пока не все, ✅
когда все — нажатие снимает всех), профили с отметками и листанием, отмена и «Далее». Отмеченные живут в данных
диалога: в данные кнопки (64 байта) набор не влезет."""
from __future__ import annotations

from typing import AbstractSet, Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BroadcastCB
from awgbot.render import chat
from awgbot.render.broadcast import targets as words

SCREEN: Final = "bcast"              # имя списка: у кнопок листания и памяти страниц — одно


def targets(rows: Sequence[tuple[int, str, str]], picked: AbstractSet[int], ext: bool,
            page: int = 0) -> InlineKeyboardMarkup:
    """`rows` — (номер профиля, имя, пометка подписки) в порядке списка."""
    ids = [r[0] for r in rows]
    every = bool(ids) and all(i in picked for i in ids)
    return ui.rows(
        (words.toggle(ext, words.EXT), BroadcastCB(action="ext")),
        (words.toggle(every, words.ALL), BroadcastCB(action="all")),
        *ui.paged(rows, page, static=3, screen=SCREEN, ref=0, back=BroadcastCB(action="targets").pack(),
                  button=lambda _i, r: (words.entry(r[0] in picked, r[1], r[2]), BroadcastCB(action="tgl", ref=r[0]))),
        [(chat.CONFIRM_CANCEL, BroadcastCB(action="cancel")), (words.NEXT, BroadcastCB(action="next"))])


__all__ = ["SCREEN", "targets"]
