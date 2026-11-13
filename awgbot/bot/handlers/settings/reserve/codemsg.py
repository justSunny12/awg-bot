"""codemsg.py — сообщение с аварийным кодом (Т-Р18): отдельное, со звуком, с «✉️ Отправить на e-mail» при
подключённом ящике; удаляется через 10 минут. Общее у кнопок «🆘 Аварийный код» (код — ответом действия
агента) и у событий канала пары и такта (код — прежним слоем)."""
from __future__ import annotations

import asyncio
import logging

from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.texts.reserve import notices

log = logging.getLogger("awgbot.handlers.settings")
CODE_TTL = 10 * 60


async def _delete_later(bot, chat_id: int, message_id: int, delay: int = CODE_TTL) -> None:
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id, message_id)
    except Exception:                                     # noqa: BLE001
        pass


async def post(bot, chat_id: int, code: str, *, email: bool, why: str = ""):
    """Сообщение с кодом; `why` — почему код новый (пусто — показ прежнего). Не ушло — `None`."""
    text = notices.code_renewed(code, why) if why else notices.code_issued(code)
    try:
        return await bot.send_message(chat_id, text, reply_markup=rkb.code_message(email))
    except Exception as e:                                # noqa: BLE001
        log.warning("резерв: код не отправлен: %s", e)
        return None


def forget_later(bot, sent) -> None:
    """Удалить сообщение с кодом через `CODE_TTL`."""
    asyncio.get_running_loop().create_task(_delete_later(bot, sent.chat.id, sent.message_id))


__all__ = ["CODE_TTL", "forget_later", "post"]
