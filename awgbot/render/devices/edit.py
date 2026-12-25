"""edit.py — слова правки имени своего устройства: приглашение к новому имени и, у администратора, итог смены.
Имена экранируются здесь."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.screen import head
from awgbot.render.textfmt import rich

RENAME_ASK: Final = "Пришли новое имя"


def rename(name: str) -> tuple[str, ...]:
    """Слой: «✏️ Имя устройства · сейчас «Телефон»» и приглашение."""
    return rich.para(f"✏️ <b>Имя устройства</b> · сейчас «{escape(name)}»"), rich.para(RENAME_ASK)


def rename_prompt(name: str) -> str:
    """То же прежним видом — администратору."""
    return f"{head('✏️ Имя устройства', meta=[f'сейчас «{escape(name)}»'])}\n\n{RENAME_ASK}"


def renamed(old: str, new: str) -> str:
    return f"✅ Имя устройства: {escape(old)} → {escape(new)}"


__all__ = ["RENAME_ASK", "rename", "rename_prompt", "renamed"]
