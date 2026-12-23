"""transfer.py — слова передачи своего устройства другу: подтверждение и его кнопка. Имена экранируются здесь."""
from __future__ import annotations

from html import escape
from typing import Final

DO: Final = "👤 Передать"


def ask(name: str) -> str:
    return (f"👤 Передать устройство «{escape(name)}» другу?\n"
            "Друг получит приглашение и подключит это устройство у себя; у тебя VPN по нему работать перестанет — "
            "заведи себе новое. Устройство останется в твоём лимите")


__all__ = ["DO", "ask"]
