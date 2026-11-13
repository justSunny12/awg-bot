"""restoreask.py — резервная копия, присланная в чат сервера AWG: осмотр и вопрос с планом над клиентом
агента.

Файл скачан, узнан как резервная копия и убран из чата вызывающим (handlers/restore: в копии ключи, в
чате ей не место). Здесь — осмотр операцией модуля копий от приславшего (`inspect`): файл уходит
агенту дескриптором временного файла, без пути на диске; годная копия отложена агентом под отпечатком
(на час, одна за раз) — кнопка «♻️ Восстановить» найдёт её и после сброса диалога. Шаги и слова —
прежние:

- не годится — «⚠️ Файл не принят: …» словами отказа осмотра (команда терминала — моноширинным);
- годится — вопрос с планом живым меню; прежний вопрос — о другом файле: под кат с пометкой «не
  актуально» и одной кнопкой «Скрыть», а не живая «♻️ Восстановить»; в данных диалога — только
  отпечаток, номер и текст вопроса.

Ключ повтора — от сообщения с файлом: повтор доставки того же обновления копию второй раз не
осматривает.
"""
from __future__ import annotations

import tempfile
from typing import Any, Final

from awgbot.bot import keyboards as kb
from awgbot.bot import roles, texts
from awgbot.bot.agent import ApiError
from awgbot.bot.errors import error_text, spoken
from awgbot.bot.handlers.common import send_menu_to
from awgbot.bot.screens.profiles import bot_name
from awgbot.bot.sections import backup as section
from awgbot.bot.texts.settings.backup import restore_plan_text
from awgbot.proto.types import Fd

NAME_MAX: Final = 255                      # имя присланного файла в договоре осмотра (`FileName`)


async def offer(message: Any, agent: Any, store: Any, state: Any, blob: bytes) -> None:
    """Осмотр файла сообщения `message` (байты — `blob`) и вопрос с планом (см. шапку)."""
    name = str(getattr(message.document, "file_name", "") or "")
    try:
        got = await _inspect(agent, blob, name if len(name) <= NAME_MAX else "")
    except ApiError as e:
        if not spoken(e):
            raise
        await message.answer(texts.restore_rejected(error_text(e)))
        return
    await ask(message.bot, store, state, message.chat.id, got)


async def _inspect(agent: Any, blob: bytes, name: str) -> Any:
    """Файл — агенту дескриптором временного файла: копия бывает до 20 МБ, телом сообщения её не
    передать; дескриптор агент получает свой, файл с ключами на диске не остаётся."""
    with tempfile.TemporaryFile(prefix="awg-bot-restore-") as f:
        f.write(blob)
        f.flush()
        f.seek(0)                                  # агент читает с текущего места: смещение у дескрипторов общее
        return await agent.backups.inspect(Fd(f.fileno()), name)


async def ask(bot: Any, store: Any, state: Any, chat_id: int, got: Any) -> None:
    """Вопрос с планом осмотренной копии (`Inspection`) живым меню (см. шапку)."""
    data = await state.get_data()
    prev = data.get("restore_qmid")
    if prev:
        # прежний вопрос — под кат с пометкой «не актуально», единственная кнопка — «Скрыть»
        try:
            await bot.edit_message_text(texts.stale_finisher(texts.RESTORE_REPLACED, str(data.get("restore_qtext") or "")),
                                        chat_id=chat_id, message_id=int(prev), reply_markup=kb.hide_only())
        except Exception:                          # noqa: BLE001 — сообщение удалено или старое
            pass
    text = restore_plan_text(got.plan, await bot_name(bot))
    qmid = await send_menu_to(bot, store, chat_id, text, section.restore_confirm_kb(roles.MAIN, got.fp))
    await state.update_data(restore_fp=got.fp, restore_qmid=qmid, restore_qtext=text)


__all__ = ["NAME_MAX", "ask", "offer"]
