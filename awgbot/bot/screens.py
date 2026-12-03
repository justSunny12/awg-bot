"""screens.py — реестр экранов: вид → сборщик, (вид, ref) → (текст, клавиатура).

Одна точка для входов, которым нужен экран без нажатия на его кнопку: возврат после текстового
ввода и отмены под приглашением, ссылки `/start <параметр>` в текстах, кнопки в уведомлениях.
Сборщики живут в модулях разделов и регистрируются ими (`register`); реестр их только зовёт и сам
ни одного не знает — каркас не тянет разделы при загрузке.

Сборщик — `async builder(ref, **ctx) -> (текст, клавиатура) | None`: `ref` — параметр экрана
(профиль, устройство, слот), `ctx` — то, что вызывающий знает об обновлении (роль, чат, диалог).
`None` — экрана нет (чужой `ref`, у роли такого экрана нет); вызывающий подставит главную.

Данные обновления обработчика вызывающий отдаёт как есть (`data`): служебные имена (`SERVICE` — бот и номер чата,
которые вызывающий называет сам или которые у сборщика своим параметром) снимает реестр, а не каждое место вызова.
Тем же правилом (`context`) пользуются те, кто зовёт сборщик главной мимо реестра: им важен отказ агента, который
реестр глушит.
"""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Final, Mapping

from aiogram.types import InlineKeyboardMarkup

log = logging.getLogger(__name__)

Parts = tuple[str, InlineKeyboardMarkup]
Builder = Callable[..., Awaitable[Parts | None]]

_BUILDERS: dict[str, Builder] = {}

# имена данных обновления, которые сборщику не передаются как есть: бота сборщик не берёт (aiogram кладёт его в
# данные обработчика), номер чата вызывающий называет сам — иначе одно имя пришло бы дважды
SERVICE: Final = frozenset({"bot", "chat_id"})


def context(data: Mapping[str, Any] | None = None, /, **extra: Any) -> dict[str, Any]:
    """Данные обновления без служебных имён и поверх них — то, что вызывающий называет сам (`extra`)."""
    out = {k: v for k, v in (data or {}).items() if k not in SERVICE}
    out.update(extra)
    return out


def register(kind: str, builder: Builder) -> None:
    """Сборщик вида. Второй сборщик того же вида — ошибка сборки: молча заменённый экран
    показывал бы не тот раздел, который его зарегистрировал первым."""
    if kind in _BUILDERS:
        raise ValueError(kind)
    _BUILDERS[kind] = builder


async def render(kind: str, ref: int = 0, data: Mapping[str, Any] | None = None, /, **extra: Any) -> Parts | None:
    """(текст, клавиатура) экрана или None, если экрана нет. `data` — данные обновления как есть, `extra` — что
    вызывающий называет сам (`context`). Ошибок наружу не бросает — вызывающий подставит главную; упавший
    сборщик — строка журнала."""
    builder = _BUILDERS.get(kind)
    if builder is None:
        return None
    try:
        return await builder(int(ref or 0), **context(data, **extra))
    except Exception as e:                             # noqa: BLE001 — отмена задачи проходит мимо
        log.warning("screens: экран %s/%s не собрался: %s", kind, ref, e)
        return None


__all__ = ["SERVICE", "Parts", "Builder", "context", "register", "render"]
