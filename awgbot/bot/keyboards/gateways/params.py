"""Кнопки «⚙️ Параметры РФ-доступа»: «изменить» у параметра, ряды слоя выбора, обновление списков, вопрос о выключении.

Ряды слоя — все значения, которые допускает объявление ключа: перечнем владеет настройка, а не экран.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from awgbot.agent.settings.model import Setting
from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.render import chat
from awgbot.render.gateways import params as words
from awgbot.render.gateways import terms as common

KIND: Final = sections.kind(kb.PARAMS)
# свои действия раздела (`kb.do`)
LISTS: Final = "lists"
OFF: Final = "off"
OFF_YES: Final = "off!"


def change(s: Setting[Any]) -> str:
    """«изменить» — слой выбора параметра."""
    return sections.picks(kb.PARAMS, s, common.EDIT)


def refresh() -> str:
    return ui.word(words.REFRESH, kb.do(kb.PARAMS, LISTS))


def off() -> str:
    return ui.row((words.OFF, kb.do(kb.PARAMS, OFF), "danger"))


def _no() -> tuple[str, CancelCB]:
    return chat.NO, CancelCB(kind=KIND)


def off_answers() -> str:
    return ui.row((words.OFF_YES, kb.do(kb.PARAMS, OFF_YES), "danger"), _no())


def choices(s: Setting[Any], label: Callable[[int], str]) -> str:
    """Значения объявления — одним рядом, «Отмена» — своим."""
    return ui.row(*((label(int(c)), sections.choice(kb.PARAMS, s, str(c))) for c in s.limits.choices)) + ui.row(_no())


__all__ = ["KIND", "LISTS", "OFF", "OFF_YES", "change", "choices", "off", "off_answers", "refresh"]
