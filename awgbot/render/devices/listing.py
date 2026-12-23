"""listing.py — слова «📱 Устройства» пользователя и гостя: шапка с числом мест и переданными от друга, строка «лимит
исчерпан», подпись устройства от друга на кнопке.

Переданных от нескольких владельцев одним именем не назвать — тогда «от друзей», как в хвосте главной."""
from __future__ import annotations

from typing import Final

from awgbot.render.devices import creation
from awgbot.render.devices.terms import person
from awgbot.render.panel.client import Owner
from awgbot.render.screen import head

TITLE: Final = "📱 Устройства"


def mine(used: int, limit: int, held_n: int, owner: Owner | None, *, full: bool) -> str:
    """«📱 Устройства · 2 из 3 (+1 от профиля Петя)»; без предела — без «из»; мест нет — строка, сколько удалить."""
    meta = f"{used} из {limit}" if limit else str(used)
    if held_n:
        meta += f" (+{held_n} от профиля {person(owner)})" if owner is not None else f" (+{held_n} от друзей)"
    text = head(TITLE, meta=[meta])
    return f"{text}\n{creation.full(used, limit)}" if full else text


def guest(n: int, owner: Owner | None) -> str:
    """«📱 Устройства · 2 · от профиля Вася»; ничего нет — один заголовок."""
    if not n:
        return head(TITLE)
    return head(TITLE, meta=[str(n), f"от профиля {person(owner)}" if owner is not None else ""])


def held_row(label: str, owner: str) -> str:
    """Кнопка устройства от друга: подпись ряда и чьё оно — текстом, разметки на кнопке нет."""
    return f"{label} · от профиля {owner}"


__all__ = ["TITLE", "guest", "held_row", "mine"]
