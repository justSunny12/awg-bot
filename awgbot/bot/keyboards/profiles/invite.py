"""Клавиатуры приглашения профиля у администратора: под приглашением — «📤 Отправить» и «📋 Скопировать» (общий ряд
приглашения), ниже — «👤 В карточку»."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.invite import invite_kb
from awgbot.render.profiles import invite as words


def invite_menu(plain_text: str, link: str, profile: int) -> InlineKeyboardMarkup:
    """Под приглашением профиля одним сообщением: кнопки отправки несут только текст приглашения (не сводку под
    чертой), ниже — «👤 В карточку»."""
    return ui.rows(*invite_kb(plain_text, link).inline_keyboard, (words.TO_CARD, ClientCB(action="open", client_id=profile)))


__all__ = ["invite_menu"]
