"""screens.py — реестр экранов: вид → сборщик, (вид, ref) → (текст, клавиатура).

Одна точка для входов, которым нужен экран без нажатия на его кнопку: возврат после текстового
ввода и отмены под приглашением, ссылки `/start <параметр>` в текстах, кнопки в уведомлениях.
Сборщики живут в модулях разделов и регистрируются ими (`register`); реестр их только зовёт и сам
ни одного не знает — каркас не тянет разделы при загрузке.

Сборщик — `async builder(ref, **ctx) -> (текст, клавиатура) | None`: `ref` — параметр экрана
(профиль, устройство, слот), `ctx` — то, что вызывающий знает об обновлении (роль, чат, диалог).
`None` — экрана нет (чужой `ref`, у роли такого экрана нет); вызывающий подставит главную.
"""
from __future__ import annotations

import logging
from typing import Awaitable, Callable

from aiogram.types import InlineKeyboardMarkup

log = logging.getLogger(__name__)

Parts = tuple[str, InlineKeyboardMarkup]
Builder = Callable[..., Awaitable[Parts | None]]

_BUILDERS: dict[str, Builder] = {}


def register(kind: str, builder: Builder) -> None:
    """Сборщик вида. Второй сборщик того же вида — ошибка сборки: молча заменённый экран
    показывал бы не тот раздел, который его зарегистрировал первым."""
    if kind in _BUILDERS:
        raise ValueError(kind)
    _BUILDERS[kind] = builder


async def render(kind: str, ref: int = 0, **ctx: object) -> Parts | None:
    """(текст, клавиатура) экрана или None, если экрана нет. Ошибок наружу не бросает — вызывающий
    подставит главную; упавший сборщик — строка журнала."""
    builder = _BUILDERS.get(kind)
    if builder is None:
        return None
    try:
        return await builder(int(ref or 0), **ctx)
    except Exception as e:                             # noqa: BLE001 — отмена задачи проходит мимо
        log.warning("screens: экран %s/%s не собрался: %s", kind, ref, e)
        return None


__all__ = ["Parts", "Builder", "register", "render"]
