"""keyboards — инлайн-клавиатуры бота; данные кнопок — из `callbacks`.

Построители собирают разметку описанием через `ui.rows` (ряды как есть, хвосты `ui.back` /
`ui.to_menu`, сетка `ui.grid`); `InlineKeyboardBuilder` не используется. Пакет режется по экранам:
`common` — клавиатуры каркаса (подтверждение, отмена ввода, «в меню», «скрыть»); клавиатуры разделов
приходят своими модулями вместе с разделами.
"""
from __future__ import annotations

from .common import append_hide_row, cancel_input, confirm, hide_only, reply_hide, to_menu

__all__ = ["append_hide_row", "cancel_input", "confirm", "hide_only", "reply_hide", "to_menu"]
