"""Кнопки мастера почтового ящика: вопросы мастера и «изменить» у ответа черновика. Вход в мастер — `mailbox.SETUP`,
«Отмена» любого шага — раздел, откуда начали (её ставит показ ввода)."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render.settings import terms as words

REDO: Final = "setup_redo"               # «изменить» у ответа: вопрос — в `val`
# вопросы мастера; первые три — ответы черновика, у них есть «изменить»
ADDRESS: Final = "address"
IMAP: Final = "imap"
SMTP: Final = "smtp"
IMAP_PORT: Final = "imap_port"
SMTP_PORT: Final = "smtp_port"
PASSWORD: Final = "password"
CHANGES: Final = (ADDRESS, IMAP, SMTP)


def change(at: str) -> str:
    return ui.word(words.EDIT, SetCB(sec=terms.MAIL, act="do", key=REDO, val=at))


__all__ = ["ADDRESS", "CHANGES", "IMAP", "IMAP_PORT", "PASSWORD", "REDO", "SMTP", "SMTP_PORT", "change"]
