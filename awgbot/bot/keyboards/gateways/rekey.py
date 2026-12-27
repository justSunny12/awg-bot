"""Кнопки «🔑 Ключи линка»: шлюз в выборе — вопрос о нём, ответы вопроса, путь и панель.

Раздел в данных кнопок — `lk`, прежнее имя: кнопку входа рисует «🔧 Сервис» (`keyboards/settings/service.py`,
`LINK_KEYS`), его же модуль клавиатур здесь не берут. Путь и панель — «Сервиса»: экран открывается из него.
"""
from __future__ import annotations

from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.keyboards.gateways import terms as gw_kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.middleware import ADMIN
from awgbot.render import chat
from awgbot.render.device_label import GATEWAY
from awgbot.render.gateways import rekey as words
from awgbot.render.gateways import terms as gw
from awgbot.render.settings import terms as settings_words
from awgbot.render.textfmt.fit import Step

SEC: Final = gw_kb.KEYS                    # = `keyboards/settings/service.LINK_KEYS`: кнопка входа — у «Сервиса»
PICK: Final = "pick"
ASK: Final = "ask"
YES: Final = "yes"
RECALL: Final = gw_kb.RECALL               # вопрос об отзыве с карточки шлюза
RECALL_YES: Final = "recall_yes"
KIND: Final = "gw_rekey"                   # выбор шлюза; хозяин вопроса, открытого из него
HOME: Final = sections.kind(sections.SERVICE)  # «Сервис»: хозяин вопроса без выбора и экран исхода


def at(key: str, slot: int = 0) -> SetCB:
    return SetCB(sec=SEC, act="do", key=key, val=str(slot) if slot else "")


def gateway(label: str, slot: int) -> str:
    """Шлюз в выборе — слово-кнопка вопроса о нём; `label` — простой текст."""
    return ui.word(f"{GATEWAY} {label}", at(ASK, slot))


def answers(slot: int, back: str, *, danger: bool) -> str:
    """«Сменить» слева (у шлюза, который несёт трафик, — опасным), «Отмена» — к экрану `back` под вопросом."""
    return ui.row((words.CHANGE, at(YES, slot), "danger" if danger else ""), (chat.NO, CancelCB(kind=back)))


def recall_answers(slot: int, back: str, ref: int) -> str:
    """«Отозвать» слева, «Отмена» — к экрану (`back`, `ref`) под вопросом."""
    return ui.row((words.RECALL, at(RECALL_YES, slot)), (chat.NO, CancelCB(kind=back, ref=ref)))


def path() -> tuple[Step, ...]:
    return *sections.path((sections.SERVICE, settings_words.SERVICE)), Step(gw.step(words.TITLE))


def under() -> InlineKeyboardMarkup:
    """Панель «Сервиса»: выбор открывается, только когда шлюзы есть."""
    got = bar(ADMIN, "settings", gateways=True, at_root=False)
    assert got is not None
    return got


__all__ = ["ASK", "HOME", "KIND", "PICK", "RECALL", "RECALL_YES", "SEC", "YES", "answers", "at", "gateway", "path",
           "recall_answers", "under"]
