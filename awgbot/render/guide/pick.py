"""pick.py — «📶 Получаем настройки»: выбор устройства, которое настраивают. Последняя строка — по тому, что ниже:
текст не обещает кнопки, которой нет. Гостю завести нечего; пользователю без места — только выбор; без устройств —
сначала заведение. Блоками: ввод имени нового устройства ложится слоем поверх."""
from __future__ import annotations

from typing import Final

from awgbot.render.guide.terms import NONE_HELD
from awgbot.render.textfmt import rich

HEAD: Final = "📶 <b>Получаем настройки</b>"
WHY: Final = "Для подключения нужны настройки — у каждого устройства свои."
PICK: Final = "Выбери устройство, которое настраиваешь 👇"
PICK_OR_ADD: Final = "Выбери устройство, которое настраиваешь, или добавь новое 👇"
ADD_FIRST: Final = "Сначала добавь устройство 👇"


def text(*, guest: bool, has_devices: bool, can_add: bool) -> str:
    if guest:
        last = PICK if has_devices else NONE_HELD
    elif not has_devices:
        last = ADD_FIRST
    else:
        last = PICK_OR_ADD if can_add else PICK
    return rich.para(HEAD) + rich.para(WHY, last)


__all__ = ["ADD_FIRST", "HEAD", "NONE_HELD", "PICK", "PICK_OR_ADD", "WHY", "text"]
