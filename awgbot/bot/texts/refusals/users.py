"""users.py — слова отказов модуля профилей: новое приглашение профилю.

Те же, что говорил прежний слой, перевыпуская приглашение (профиля нет, приглашение уже
предъявлено): бот, перешедший на агента, говорит администратору то же самое.
"""
from __future__ import annotations

from typing import Final, Mapping

WORDS: Final[Mapping[tuple[str, str], str]] = {
    ("users.invite", "no_profile"): "Пользователь не найден",
    ("users.invite", "active"): "Пользователь уже активирован — инвайт не нужен",
}

__all__ = ["WORDS"]
