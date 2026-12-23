"""pick.py — выбор устройства на «📶 Получаем настройки»: по кнопке на устройство со значком, листание, «➕ Устройство»
(пользователю, пока есть место) и выход. Отдельной «Далее» нет — дальше ведут кнопки устройств.

Листание (`SCREEN` — имя списка) несёт колбэк этого экрана: тот же обработчик рисует выбор с запомненной страницы."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, GuideCB
from awgbot.bot.keyboards.device_row import Row
from awgbot.bot.keyboards.guide import route
from awgbot.render.devices import terms

SCREEN: Final = "guidedev"


def pick_kb(rows: Sequence[Row], variant: str, *, page: int, can_add: bool, guest: bool) -> InlineKeyboardMarkup:
    return ui.rows(*ui.paged(rows, page, static=2 if can_add else 1, screen=SCREEN, ref=0,
                             back=GuideCB(guide=variant, step=0).pack(),
                             button=lambda _i, r: (r.label, DeviceCB(action=route.PICK, device_id=r.device))),
                   (terms.ADD, GuideCB(guide=variant, step=-1)) if can_add else None,
                   route.to_menu(guest))


__all__ = ["SCREEN", "pick_kb"]
