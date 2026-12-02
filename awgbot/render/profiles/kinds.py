"""kinds.py — слова вида периода подписки, общие экранам раздела: подпись кнопки срока, «∞», вид в именительном
падеже (строка подписки карточки) и в винительном («продлена на месяц»), отказ «вида нет в настройках».

Короткие подписи — у известных видов; вид, которого здесь нет, называет подпись установки, нет и её — сам код
вида. Одно место на раздел: мастер и продление показывают один вид одной подписью.
"""
from __future__ import annotations

from typing import Final

SHORT: Final = {"day": "День", "week": "Неделя", "month": "Месяц", "year": "Год"}
FOREVER: Final = "∞"                                 # срок «бессрочно» на кнопке нового профиля
_NOMINATIVE: Final = {"day": "день", "week": "неделя", "month": "месяц", "year": "год"}
_ACCUSATIVE: Final = {"day": "день", "week": "неделю", "month": "месяц", "year": "год"}


def label(kind: str, installed: str) -> str:
    """Подпись кнопки срока: короткая у известного вида, иначе — подпись установки, нет и её — код вида."""
    return SHORT.get(kind) or installed or kind


def nominative(kind: str | None) -> str:
    """«месяц» строки подписки; вида нет или он неизвестен — пусто."""
    return _NOMINATIVE.get(kind or "", "")


def accusative(kind: str) -> str:
    """«неделю» следа продления; неизвестный вид — сам код."""
    return _ACCUSATIVE.get(kind, kind)


def unknown(kind: str) -> str:
    """Вида периода нет в настройках установки (их сменили, пока экран был открыт)."""
    return f"Неизвестный период: {kind}"


__all__ = ["FOREVER", "SHORT", "accusative", "label", "nominative", "unknown"]
