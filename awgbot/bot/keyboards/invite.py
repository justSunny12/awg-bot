"""Клавиатура приглашения: «📤 Отправить» — выбор чата (t.me/share) с текстом приглашения, «📋 Скопировать» — тот же
текст в буфер. Общая приглашению профиля у администратора и приглашению другу; выходы под ней — у раздела."""
from __future__ import annotations

from typing import Final
from urllib.parse import quote

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.render import chat

COPY_MAX: Final = 256                 # предел текста кнопки копирования Telegram


def invite_kb(plain_text: str, link: str) -> InlineKeyboardMarkup:
    share = f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(plain_text, safe='')}"
    return ui.rows([ui.btn(chat.SEND, url=share), ui.btn(chat.COPY, copy=plain_text[:COPY_MAX])])


__all__ = ["invite_kb"]
