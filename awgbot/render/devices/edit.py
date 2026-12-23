"""edit.py — слова правки имени своего устройства: приглашение к новому имени и итог смены. Имена экранируются здесь."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.screen import head

RENAME_ASK: Final = "Пришли новое имя"


def rename_prompt(name: str) -> str:
    """«✏️ Имя устройства · сейчас «Телефон»» и приглашение."""
    return f"{head('✏️ Имя устройства', meta=[f'сейчас «{escape(name)}»'])}\n\n{RENAME_ASK}"


def renamed(old: str, new: str) -> str:
    return f"✅ Имя устройства: {escape(old)} → {escape(new)}"


__all__ = ["RENAME_ASK", "rename_prompt", "renamed"]
