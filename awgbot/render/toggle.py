"""toggle.py — тумблер строкой таблицы: положение и глагол, который его меняет. Одни слова у доступа устройств и у
настроек."""
from __future__ import annotations

from typing import Final

ON: Final = "✅ вкл"
OFF: Final = "☑️ выкл"
TURN_ON: Final = "включить"
TURN_OFF: Final = "выключить"


def state(on: bool, verb: str = "") -> str:
    """Значение строки; `verb` — слово-кнопка, пусто — менять положение не смотрящему."""
    return " · ".join(filter(None, (ON if on else OFF, verb)))


def said(what: str, on: bool) -> str:
    """Всплывашка: «Тихие часы: вкл»."""
    return f"{what}: {'вкл' if on else 'выкл'}"


__all__ = ["OFF", "ON", "TURN_OFF", "TURN_ON", "said", "state"]
