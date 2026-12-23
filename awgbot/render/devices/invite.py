"""invite.py — слова приглашения другу на устройство, общие у передачи своего и у нового устройства другу: сообщение
для пересылки (ссылка с кодом и команда), текст кнопок «📤 Отправить» и «📋 Скопировать» и завершитель под ним.

Текст кнопок — простой, без разметки; имя в нём длиннее `NAME_MAX` режется. В сообщении имя экранируется здесь.
"""
from __future__ import annotations

from html import escape
from typing import Final

NAME_MAX: Final = 40                    # имя в тексте кнопок: длиннее — до NAME_MAX - 1 знаков и «…»


def _short(name: str) -> str:
    return name if len(name) <= NAME_MAX else name[:NAME_MAX - 1] + "…"


def invite(name: str, url: str, bot: str, code: str) -> str:
    return (f"Твоё приглашение для устройства «{escape(name)}» 👇\n{url}\n"
            f"или <a href=\"https://t.me/{bot}\">в боте</a>: <code>/code {code}</code>")


def plain(name: str, url: str, bot: str, code: str) -> str:
    """Текст для пересылки — его несут кнопки «📤 Отправить» и «📋 Скопировать»."""
    return f"Твоё приглашение для устройства «{_short(name)}»: {url} или в Telegram-боте @{bot}: /code {code}"


def sent(name: str) -> str:
    """Завершитель под приглашением."""
    return f"☝️ Отправь приглашение другу — он активирует и получит устройство «{escape(name)}»"


__all__ = ["NAME_MAX", "invite", "plain", "sent"]
