"""listing.py — слова списка профилей администратора: шапка с числом и «онлайн N», значок состояния профиля."""
from __future__ import annotations

from typing import AbstractSet, Final

from awgbot.render.screen import head

TITLE: Final = "👥 Профили"
EMPTY: Final = "Профилей пока нет"


def header(n: int, online: int) -> str:
    """«👥 Профили · 4 · онлайн 2»; пустой список — словом, а не двумя нулями."""
    if not n:
        return head(TITLE) + "\n\n" + EMPTY
    return head(TITLE, meta=[str(n), f"онлайн {online}"])


def state_icon(*, reasons: AbstractSet[str], expired: bool, pending: bool, online: bool) -> str:
    """Один значок по приоритету: ⛔ закрыт чем-то, кроме паузы → ⏸️ пауза → ⛔ подписка истекла (и когда такт
    сроков ещё не закрыл профиль: доступа нет) → ⏳ приглашение не принято → 🟢 на связи → 🔴 не на связи."""
    if set(reasons) - {"paused"}:
        return "⛔"
    if "paused" in reasons:
        return "⏸️"
    if expired:
        return "⛔"
    if pending:
        return "⏳"
    return "🟢" if online else "🔴"


def entry(icon: str, name: str) -> str:
    """Подпись кнопки профиля в списке."""
    return f"{icon} {name}"


__all__ = ["EMPTY", "TITLE", "entry", "header", "state_icon"]
