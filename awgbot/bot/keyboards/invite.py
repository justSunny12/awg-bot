"""Клавиатуры приглашения: «📤 Отправить» — выбор чата (t.me/share) с текстом приглашения, «📋 Скопировать» — тот же
текст в буфер. Под приглашением профиля у администратора — ещё «👤 В карточку» и «⬅️ В меню»; приглашение другу
(раздел пользователя) берёт только первый ряд."""
from __future__ import annotations

from typing import Final
from urllib.parse import quote

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.keyboards.profiles.create import to_client_card
from awgbot.render.profiles import create as words

COPY_MAX: Final = 256                 # предел текста кнопки копирования Telegram


def invite_kb(plain_text: str, link: str) -> InlineKeyboardMarkup:
    share = f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(plain_text, safe='')}"
    return ui.rows([ui.btn(words.SEND, url=share), ui.btn(words.COPY, copy=plain_text[:COPY_MAX])])


def invite_menu(plain_text: str, link: str, profile: int) -> InlineKeyboardMarkup:
    """Под приглашением профиля одним сообщением: кнопки отправки несут только текст приглашения (не сводку под
    чертой), ниже — выходы в карточку и на главную."""
    return InlineKeyboardMarkup(inline_keyboard=[*invite_kb(plain_text, link).inline_keyboard,
                                                 *to_client_card(profile).inline_keyboard])


__all__ = ["invite_kb", "invite_menu"]
