"""Клавиатуры приглашения профиля у администратора: под приглашением — «📤 Отправить» и «📋 Скопировать» (общий ряд
приглашения), ниже — «👤 В карточку» и «⬅️ В меню»."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.keyboards.invite import invite_kb
from awgbot.render.profiles import invite as words


def to_client_card(profile: int) -> InlineKeyboardMarkup:
    return ui.rows([(words.TO_CARD, ClientCB(action="open", client_id=profile)), ui.to_menu(Menu(action="main"))])


def invite_menu(plain_text: str, link: str, profile: int) -> InlineKeyboardMarkup:
    """Под приглашением профиля одним сообщением: кнопки отправки несут только текст приглашения (не сводку под
    чертой), ниже — выходы в карточку и на главную."""
    return InlineKeyboardMarkup(inline_keyboard=[*invite_kb(plain_text, link).inline_keyboard,
                                                 *to_client_card(profile).inline_keyboard])


__all__ = ["invite_menu", "to_client_card"]
