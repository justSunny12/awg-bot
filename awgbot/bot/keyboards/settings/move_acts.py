"""Кнопки вопросов переезда под «🔧 Сервис»: начать, завершить, отменить. Кнопка «да» — ключ вопроса с «!»: без открытого
вопроса она устаревшая. Завершение и отмена — красные: первое обрывает связь не переехавшим, второе снимает начатое."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render import chat
from awgbot.render.settings import move_acts as words

def yes(key: str) -> SetCB:
    """«Да» вопроса `key`."""
    return terms.mig(f"{key}!")


def _cancel() -> tuple[str, CancelCB]:
    return chat.NO, CancelCB(kind=terms.kind(terms.SERVICE))


def start() -> str:
    return ui.row((words.START_GO, yes(terms.START)), _cancel())


def finish() -> str:
    return ui.row((words.FINISH_GO, yes(terms.FINISH), "danger"), _cancel())


def cancel() -> str:
    return ui.row((words.CANCEL_GO, yes(terms.CANCEL), "danger"), _cancel())


__all__ = ["cancel", "finish", "start", "yes"]
