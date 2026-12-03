"""expiring.py — слова «🟡 Истекают» у администратора: шапка с числом и страницей (пустой список — без числа),
строка на профиль (имя ссылкой на карточку, остаток коротко, конец), подпись кнопки продления из списка.

Остаток — по готовым секундам агента (`Expiring.left_s`), конец — настоящий (`Sub.end_shown`): у приостановки он
отложен, и показывать записанный значило бы назвать не тот день.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.profiles.terms import left_brief
from awgbot.render.screen import head

TITLE: Final = "🟡 Истекают"
EMPTY: Final = "Истекающих подписок нет"
SEP: Final = "\n\n"                       # записи списка — через пустую строку
_NAME_MAX: Final = 15                     # имя на кнопке «⏱» длиннее — обрезается: ряд из двух кнопок


def header(n: int, page: str = "") -> str:
    """«🟡 Истекают: 25 · стр. 1 из 2»; одна страница — без метки."""
    return head(TITLE, value=str(n), meta=[page])


def empty() -> str:
    """Никто не истекает: шапка без числа (нули не выводим) и слово."""
    return head(TITLE) + SEP + EMPTY


def row(clock: Clock, who: str, left_s: int, end: Moment) -> str:
    """«[Боря] — 2 дн., до 17.09 12:00 (UTC+5)»; `who` — имя ссылкой, уже экранировано."""
    return f"{who} — {left_brief(left_s)}, до {clock.end(end)}"


def button(name: str) -> str:
    """Подпись кнопки продления из списка: «⏱ Боря»."""
    short = name if len(name) <= _NAME_MAX else name[:_NAME_MAX - 1] + "…"
    return f"⏱ {short}"


__all__ = ["EMPTY", "SEP", "TITLE", "button", "empty", "header", "row"]
