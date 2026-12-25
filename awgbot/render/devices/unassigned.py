"""unassigned.py — слова «📦 Без владельца»: путь с числом устройств, которые добавлены не ботом, таблица «имя | адрес»
и что с ними делать.

Вместо значка состояния — «✳️» у устройства без закрытого ключа на сервере: по нему и по адресу администратор узнаёт
чужой пир; имя без имени — словами по умолчанию (`device_label.title`). Двери и листание приходят готовыми.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render import device_label
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

NAME: Final = "Без владельца"            # шаг пути
NOBODY: Final = "Устройств без владельца нет"
WHAT_TO_DO: Final = "Добавлены не ботом. На карточке — передать в профиль или удалить"


def entry(name: str, address: str, *, keyed: bool) -> str:
    """Подпись двери устройства в списке."""
    shown = device_label.title(name, keyed=keyed, address=address)
    return shown if keyed else f"{device_label.KEYLESS} {shown}"


def address(value: str) -> str:
    return f"<code>{_e(value)}</code>"


def text(steps: Sequence[Step], rows: Iterable[tuple[str, str]], turns: str, *, n: int, page: tuple[int, int]) -> str:
    """Экран; никого — словами, без нуля в пути."""
    if not n:
        return rich.path(*steps, Step(NAME)) + rich.para(NOBODY)
    return "".join([rich.path(*steps, Step(NAME), tail=str(n), page=page_label(*page)), rich.table(rows), turns,
                    rich.para(WHAT_TO_DO)])


__all__ = ["NAME", "NOBODY", "WHAT_TO_DO", "address", "entry", "text"]
