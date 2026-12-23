"""targets.py — слова экрана адресатов объявления: шапка с числом отмеченных, тумблер продления, пометки подписки."""
from __future__ import annotations

from typing import Any, Final

from awgbot.render.clock import Clock
from awgbot.render.screen import head

TITLE: Final = "📢 Объявление"
TITLE_EXT: Final = "📢 Объявление с продлением"
EXT: Final = "С продлением подписки"
ALL: Final = "Все профили"
NEXT: Final = "➡️ Далее"
NO_PROFILES: Final = head(TITLE) + "\n\nПрофилей пока нет"
NO_TARGETS: Final = "Никого не отметил — выбери хотя бы один профиль"
ALL_UNLIMITED: Final = (f"Продлевать некого: у всех отмеченных подписка бессрочная. Сними «✅ {EXT}» — уйдёт обычное "
                        "объявление")


def text(selected: int, ext: bool) -> str:
    """«📢 Объявление · отмечено 2» (ноль — без хвоста); с продлением — кто получит и что значат ∞ и 🔴 у имён."""
    marked = [f"отмечено {selected}"] if selected else []
    if ext:
        return (head(TITLE_EXT, meta=marked) + "\n"
                "Получат только владельцы профилей с подпиской\n"
                "∞ — бессрочная, не продлится · 🔴 — истекла, продлится с сегодняшнего дня")
    return head(TITLE, meta=marked) + "\n" + "Получат владельцы и те, с кем они делятся устройствами"


def check(on: bool) -> str:
    return "✅" if on else "☑️"


def mark(clock: Clock, sub: Any) -> str:
    """Хвост к имени профиля с продлением: « ∞» — бессрочная, « 🔴 DD.MM» — истекла тогда-то; идущей — ничего."""
    if sub is None or sub.end_shown is None:
        return " ∞"
    if sub.status == "expired":
        return f" 🔴 {clock.date(sub.end_shown)}"
    return ""


def entry(on: bool, name: str, tail: str) -> str:
    """Подпись кнопки профиля."""
    return f"{check(on)} {name}{tail}"


def toggle(on: bool, label: str) -> str:
    return f"{check(on)} {label}"


__all__ = ["ALL", "ALL_UNLIMITED", "EXT", "NEXT", "NO_PROFILES", "NO_TARGETS", "TITLE", "TITLE_EXT", "check", "entry",
           "mark", "text", "toggle"]
