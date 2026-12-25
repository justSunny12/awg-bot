"""edit.py — слова правки имени устройства: приглашение к новому имени. Имена экранируются здесь."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.textfmt import rich

RENAME_ASK: Final = "Пришли новое имя"


def rename(name: str) -> tuple[str, ...]:
    """Слой: «✏️ Имя устройства · сейчас «Телефон»» и приглашение."""
    return rich.para(f"✏️ <b>Имя устройства</b> · сейчас «{escape(name)}»"), rich.para(RENAME_ASK)


__all__ = ["RENAME_ASK", "rename"]
