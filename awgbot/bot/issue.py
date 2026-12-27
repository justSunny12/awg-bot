"""issue.py — выдача конфига устройства человеку, одна точка для всех ролей: ссылка `vpn://` текстом, `.conf`
документом, QR — анимацией из той же ссылки.

Конфиг приходит готовым (`configs.of_device`, секрет): здесь только как его прислать. С выходом (`finisher`) пояснение
и «🏠 Главная» едут в одном сообщении с содержимым, и оно становится живым меню чата; без выхода — то же содержимое с
тем же пояснением, но без кнопок (дальше ведёт инструкция). Присланное служебное в обоих случаях: возврат в меню его убирает,
чтобы чат не копил секреты. Прежнее живое меню уходит после отправки: сорвалась она — прежнее меню на месте.

QR — анимированный GIF из двух кадров серии AmneziaVPN (`bot/qr.py`): Telegram проигрывает его в ленте, получателю
не нужно открывать файл. Картинки рисуются в потоке: это сотни миллисекунд работы процессора, цикл бота в это время
стоял бы.
"""
from __future__ import annotations

import asyncio
from typing import Final

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.configs.model import Config
from awgbot.bot import qr, show, tidy
from awgbot.bot.store import Db
from awgbot.bot.tg import refusals
from awgbot.render import issue as words

KINDS: Final = ("link", "qr", "file")
QR_FILE: Final = "amnezia_qr.gif"


def conf_name(name: str) -> str:
    """Имя файла конфига по имени устройства: буквы, цифры и «-_.», прочее — «_»; пусто — «config»."""
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name) or "config"
    return f"{safe}.conf"


async def vacate(cb: CallbackQuery, db: Db) -> tuple[bool, int | None]:
    """Нажатое уходит до выдачи (прежнее меню не висит над ключом); удалить нельзя (старше 48 ч) — гаснет, выдача
    идёт. Telegram его не нашёл — выдачи нет: нажатие пришло к уже убранному сообщению (повторная доставка,
    перезапуск стёр отметку взятия), и ключ по нему уже ушёл. Ответ — (выдавать ли, удалённое нажатое). Указатель
    живого меню на удалённое нажатое здесь не снимается: его снимет выдача (`send(gone=…)`) той же транзакцией, что
    ставит на учёт присланное, — одна запись на выдачу; не дошла выдача до записи — снимает вызывающий."""
    bot, place, mid = show.origin(cb)
    try:
        await bot.delete_message(chat_id=place.chat, message_id=mid)
    except TelegramBadRequest as e:
        if refusals.DELETE_GONE in str(e):
            await tidy.forget_nav_if(db, place, mid)
            return False, None
        await show.mute(bot, db, place.chat, mid)
        return True, None
    except Exception:                                      # noqa: BLE001 — гасим, выдача важнее
        await show.mute(bot, db, place.chat, mid)
        return True, None
    return True, mid


async def send(target: Message, db: Db, cfg: Config, name: str, kind: str, *,
               finisher: InlineKeyboardMarkup | None, gone: int | None = None) -> Message:
    """Прислать конфиг `cfg` устройства `name` в чат `target` видом `kind` (`link`, `qr`, `file`); ответ —
    присланное сообщение. `gone` — нажатое, удалённое `vacate`."""
    if kind not in KINDS:
        raise ValueError(kind)
    live = finisher is not None
    if kind == "link":
        text = f"<code>{cfg.vpn}</code>\n\n{words.finish_link(name)}"
        return await show.content_out(target, db, lambda: target.answer(
            text, reply_markup=finisher, link_preview_options=show.NO_PREVIEW), live=live, issued=True, gone=gone)
    if kind == "file":
        doc = BufferedInputFile(str(cfg.conf).encode("utf-8"), filename=conf_name(name))
        caption = words.finish_file(name)
        return await show.content_out(target, db, lambda: target.answer_document(
            doc, caption=caption, reply_markup=finisher), live=live, issued=True, gone=gone)
    gif = await asyncio.to_thread(qr.vpn_link_to_qr_gif, str(cfg.vpn))
    media = BufferedInputFile(gif, filename=QR_FILE)
    caption = words.finish_qr(name)
    return await show.content_out(target, db, lambda: target.answer_animation(
        media, caption=caption, reply_markup=finisher), live=live, issued=True, gone=gone)


__all__ = ["KINDS", "QR_FILE", "conf_name", "send", "vacate"]
