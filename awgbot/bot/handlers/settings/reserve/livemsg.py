"""livemsg.py — живое сообщение сопряжения (приглашение у пригласившего, ход у принявшего): его правят
ход сопряжения, ввод кода и отмена — по ссылке `[чат, сообщение]` из записи приглашения."""
from __future__ import annotations

import logging

log = logging.getLogger("awgbot.handlers.settings")


async def edit_live(bot, st: dict, text: str, markup=None) -> bool:
    """True — поправлено (или не изменилось); False — сообщения нет."""
    msg = st.get("msg") or []
    if len(msg) != 2:
        return False
    try:
        await bot.edit_message_text(text, chat_id=int(msg[0]), message_id=int(msg[1]), reply_markup=markup)
        return True
    except Exception as e:                                # noqa: BLE001 — удалено, не изменилось
        if "not modified" in str(e):
            return True
        log.info("резерв: живое сообщение не поправлено: %s", e)
        return False


__all__ = ["edit_live"]
