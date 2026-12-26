"""Кнопки списков переезда под «🔧 Сервис»: вход в список, дверь устройства, листание, путь."""
from __future__ import annotations

from typing import Final

from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.devices import listing
from awgbot.bot.keyboards.settings import terms
from awgbot.render.settings import terms as words
from awgbot.render.textfmt.fit import Step

SEC: Final = terms.MIG
# списки — ключами нажатия; те же ключи у кнопок прежних выпусков
PENDING: Final = "pending"
ORPHANS: Final = "orphans"
DROPPING: Final = "dropping"
KEYS: Final = frozenset({PENDING, ORPHANS, DROPPING})


def screen(key: str) -> str:
    """Имя списка у листания и памяти страниц; у «Потеряют связь» — и вид реестра экранов (ссылка на список)."""
    return f"mig_{key}"


def opens(key: str) -> SetCB:
    return SetCB(sec=SEC, act="do", key=key)


def door(label: str, device: int) -> str:
    """Дверь в карточку устройства администратора."""
    return listing.door(label, device, guest=False)


def turns(key: str, cur: int, total: int) -> str:
    return common.turns(screen(key), 0, cur, total, opens(key))


def path() -> tuple[Step, ...]:
    return terms.path((terms.SERVICE, words.SERVICE))


__all__ = ["DROPPING", "KEYS", "ORPHANS", "PENDING", "SEC", "door", "opens", "path", "screen", "turns"]
