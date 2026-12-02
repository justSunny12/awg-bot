"""Клавиатуры удаления профиля: подтверждение («⬅️ Отмена» — в экран правки) и «🔁 Повторить» после частичного."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.common import confirm
from awgbot.render.profiles import delete as words


def client_delete_confirm(profile: int) -> InlineKeyboardMarkup:
    return confirm(ClientCB(action="edit", client_id=profile), words.DELETE_DO,
                   ClientCB(action="delete_yes", client_id=profile))


def client_delete_retry(profile: int) -> InlineKeyboardMarkup:
    """Профиль не удалён (AWG не снял устройства): повторить или назад в карточку."""
    return ui.rows([(words.RETRY, ClientCB(action="delete_yes", client_id=profile)),
                    ui.back(ClientCB(action="open", client_id=profile))])


__all__ = ["client_delete_confirm", "client_delete_retry"]
