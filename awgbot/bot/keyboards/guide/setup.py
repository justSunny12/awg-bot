"""setup.py — «📶 Настраиваем устройство»: способ выдачи (номер устройства и способ едут в кнопке), «⬅️ Назад» к
выбору устройства и выход."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import GuideCB
from awgbot.bot.keyboards.guide import route
from awgbot.render import issue as words


def setup_kb(device: int, variant: str, *, guest: bool) -> InlineKeyboardMarkup:
    return ui.rows([(label, GuideCB(guide=variant, step=1, dev=device, kind=kind))
                    for label, kind in ((words.LINK, "link"), (words.QR, "qr"), (words.FILE, "file"))],
                   ui.back(GuideCB(guide=variant, step=0)),
                   route.to_menu(guest))


__all__ = ["setup_kb"]
