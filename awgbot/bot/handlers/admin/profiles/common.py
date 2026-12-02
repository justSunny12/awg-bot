"""common.py — помощники раздела профилей: предметный отказ агента словами раздела, имя бота для ссылок.

Отказ → слова. Предметный отказ (`failed{why}`) раздел переводит сам по своей таблице «код → слова» (`render`):
нажатию — всплывашкой, как прежде, вводу — строкой «⚠️ …», которую вызывающий ставит итогом первой строкой
экрана-контекста. Код, которого в таблице нет, и прочие отказы (`denied`, `unavailable`, `timeout`, `busy`) уходят
входу как есть — его слова общие для всех разделов.
"""
from __future__ import annotations

from typing import Any, Mapping

from aiogram.types import CallbackQuery, Message

from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt.atoms import fail, toast_cap


def why(e: BaseException) -> str | None:
    """Код предметного отказа операции (`failed{why}`); иной отказ — `None`."""
    if isinstance(e, RemoteError) and e.name == "failed":
        code = e.data.get("why")
        return str(code) if code else None
    return None


async def refused(event: CallbackQuery | Message, e: BaseException, words: Mapping[str, str]) -> str:
    """Слова отказа `e` по таблице кода `words`. Нажатию — всплывашка (ответ на нажатие дан); вводу — ответ —
    строка «⚠️ …» для итога первой строкой. Кода в таблице нет — отказ поднимается дальше, ко входу."""
    code = why(e)
    said = words.get(code) if code is not None else None
    if said is None:
        raise e
    if isinstance(event, CallbackQuery):
        await event.answer(toast_cap(said), show_alert=True)
        return said
    return fail(said)


def bot_name(port: Any) -> str:
    """Имя своего бота для ссылок `t.me/…?start=` — тем же путём, что у главной администратора; пусто — ссылки
    текстом."""
    return str(port.identity().username or "")


__all__ = ["bot_name", "refused", "why"]
