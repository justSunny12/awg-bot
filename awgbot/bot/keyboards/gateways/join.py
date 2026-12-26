"""join.py — кнопки выбора устройства для шлюза и вопросов перед выдачей команды.

Нажатия несут слот (`GwSlotCB`; 0 — новый шлюз): экран и вопрос перечитывают всё по нему сами. «Да» вопроса несёт,
что выбрано (`val`): кнопка вопроса, который уже сменился другим, не выпускает команду за него. Кнопки прежних
сообщений мастера с токеном (`gwm:*`) — устаревшие.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render import chat
from awgbot.render.gateways import join as words
from awgbot.render.textfmt import rich

# виды реестра — по входу; параметр — слот (0 — новый шлюз); они же имена списка у листания
NEW_KIND: Final = "gw_join"
REPLACE_KIND: Final = "gw_join_replace"
# действия внутри выбора (`GwSlotCB.action`)
PICK: Final = "join_dev"                   # `val` — устройство
FRESH: Final = "join_new"                  # новое устройство: у нового шлюза — выпуск сразу, у замены — вопрос
SAME: Final = "join_same"
KEEP: Final = "join_keep"                  # перенос настроек SSH-доступа: переключить
YES: Final = "join_yes"                    # `val` — что выбрано (`NEW`, `AGAIN` или номер устройства)
NEW: Final = "new"
AGAIN: Final = "same"


def kind(slot: int) -> str:
    return REPLACE_KIND if slot else NEW_KIND


def device(name: str, slot: int, dev: int) -> str:
    """Устройство в списке — слово-кнопка вопроса; `name` — простой текст."""
    return kb.word(words.device(name), PICK, slot, str(int(dev)))


def under(slot: int, cur: int, total: int) -> str:
    """Под списком: листание, затем новое устройство и (у замены) это же заново."""
    turns = common.turns(kind(slot), slot, cur, total, kb.at(kb.JOIN, slot))
    same = (words.SAME, kb.at(SAME, slot)) if slot else None
    return turns + ui.row((words.NEW_DEVICE, kb.at(FRESH, slot)), same)


def carry(slot: int, on: bool) -> str:
    """Слово-кнопка другого положения переноса."""
    return ui.word(words.DROP if on else words.CARRY, kb.at(KEEP, slot))


def answers(slot: int, chosen: str) -> str:
    """Ряд вопроса: выдать команду слева (у замены — опасное), «Отмена» — назад к выбору."""
    label = words.CONNECT if not slot else words.AGAIN if chosen == AGAIN else words.REPLACE
    style: rich.Style = "danger" if slot else ""
    return ui.row((label, kb.at(YES, slot, chosen), style), (chat.NO, CancelCB(kind=kind(slot), ref=slot)))


__all__ = ["AGAIN", "FRESH", "KEEP", "NEW", "NEW_KIND", "PICK", "REPLACE_KIND", "SAME", "YES", "answers", "carry", "device",
           "kind", "under"]
