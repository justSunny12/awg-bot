"""codeform.py — форма кодов, которые человек предъявляет боту: буква назначения и тело.

Назначение кода видно по самому тексту, до базы: бот решает, пропустить ли
сообщение постороннего к разбору кода, не спрашивая агента, а агент
отвергает текст не по форме, не делая из него запроса. Поэтому форма живёт
здесь, одна на обе стороны: агент выпускает коды по ней, бот её узнаёт.
"""
from __future__ import annotations

from typing import Final, Mapping

CODE_BODY: Final = 11                                    # знаков после буквы назначения — как у выданных ссылок
CODE_ALPHABET: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"   # латиница и цифры, как у выданных
PREFIX: Final[Mapping[str, str]] = {"profile": "C", "holder": "F", "admin": "A"}

_BY_PREFIX: Final[Mapping[str, str]] = {letter: purpose for purpose, letter in PREFIX.items()}
_BODY: Final = frozenset(CODE_ALPHABET)


def purpose_of(code: object) -> str | None:
    """Назначение кода по букве (`profile`, `holder`, `admin`); `None` — текст не по форме кода."""
    if not isinstance(code, str) or len(code) != 1 + CODE_BODY:
        return None
    if not _BODY.issuperset(code[1:]):
        return None
    return _BY_PREFIX.get(code[0])


def admin_shaped(text: object) -> bool:
    """Текст сообщения — код администратора по форме (пробелы по краям не в счёт)."""
    return purpose_of(str(text or "").strip()) == "admin"
