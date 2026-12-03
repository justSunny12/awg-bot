"""issue.py — выдача конфига устройства человеку, одна точка для всех ролей: ссылка `vpn://` текстом, `.conf`
документом, QR — анимацией из той же ссылки.

Конфиг приходит готовым (`configs.of_device`, секрет): здесь только как его прислать. С выходом (`finisher`) пояснение
и «⬅️ В меню» едут в одном сообщении с содержимым, и оно становится живым меню чата; без выхода — голое содержимое
с подписью по умолчанию (дальше ведёт инструкция). Присланное служебное в обоих случаях: возврат в меню его убирает,
чтобы чат не копил секреты. Прежнее живое меню гаснет после отправки: сорвалась она — кнопки прежнего меню на месте.

QR — анимированный GIF из двух кадров серии AmneziaVPN (`bot/qr.py`): Telegram проигрывает его в ленте, получателю
не нужно открывать файл. Картинки рисуются в потоке: это сотни миллисекунд работы процессора, цикл бота в это время
стоял бы.
"""
from __future__ import annotations

import asyncio
from typing import Final

from aiogram.types import BufferedInputFile, InlineKeyboardMarkup, Message

from awgbot.agent.configs.model import Config
from awgbot.bot import qr, show
from awgbot.bot.store import Db
from awgbot.render import issue as words

KINDS: Final = ("link", "qr", "file")
QR_FILE: Final = "amnezia_qr.gif"


def conf_name(name: str) -> str:
    """Имя файла конфига по имени устройства: буквы, цифры и «-_.», прочее — «_»; пусто — «config»."""
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name) or "config"
    return f"{safe}.conf"


async def send(target: Message, db: Db, cfg: Config, name: str, kind: str, *,
               finisher: InlineKeyboardMarkup | None) -> Message:
    """Прислать конфиг `cfg` устройства `name` в чат `target` видом `kind` (`link`, `qr`, `file`); ответ —
    присланное сообщение."""
    if kind not in KINDS:
        raise ValueError(kind)
    live = finisher is not None
    if kind == "link":
        text = f"<code>{cfg.vpn}</code>" + (f"\n\n{words.finish_link(name)}" if live else "")
        return await show.content_out(target, db, lambda: target.answer(
            text, reply_markup=finisher, link_preview_options=show.NO_PREVIEW), live=live, dim_after=True)
    if kind == "file":
        doc = BufferedInputFile(str(cfg.conf).encode("utf-8"), filename=conf_name(name))
        caption = words.finish_file(name) if live else words.FILE_CAPTION
        return await show.content_out(target, db, lambda: target.answer_document(
            doc, caption=caption, reply_markup=finisher), live=live, dim_after=True)
    gif = await asyncio.to_thread(qr.vpn_link_to_qr_gif, str(cfg.vpn))
    media = BufferedInputFile(gif, filename=QR_FILE)
    caption = words.finish_qr(name) if live else words.QR_CAPTION
    return await show.content_out(target, db, lambda: target.answer_animation(
        media, caption=caption, reply_markup=finisher), live=live, dim_after=True)


__all__ = ["KINDS", "QR_FILE", "conf_name", "send"]
