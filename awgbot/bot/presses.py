"""presses.py — нажатия, которые сейчас обрабатываются: по сообщению под кнопкой, в порядке прихода.

Обновления диспетчер разбирает параллельно: второе нажатие того же сообщения приходит, пока первое ждёт агента или
собирает экран. Диалог к этому времени уже взят или закрыт (`bot/dialog.py`), и второе — «кнопка устарела». Главную
новым сообщением ему слать нельзя: первое сейчас перерисует нажатое сообщение, и живых меню стало бы два. Поэтому
ответ устаревшей кнопки спрашивает `earlier`: пришедшему раньше сообщение ещё нужно — у второго гаснет только
спиннер, исход скажет первое.

Считается только пришедшее раньше: из двух нажатий одной устаревшей кнопки первое показывает главную, второе — нет.
Отмечает нажатия вход (`middleware.Gate`) на всё время обработки. Память — процесса: перезапуск обрывает и сами
нажатия.
"""
from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Final

from aiogram.types import CallbackQuery

Key = tuple[int, int, int]                          # (бот, чат, сообщение)

_running: Final[dict[Key, list[str]]] = {}


def _key(cb: CallbackQuery) -> Key | None:
    if cb.bot is None or cb.message is None:
        return None
    return cb.bot.id, cb.message.chat.id, cb.message.message_id


@contextlib.contextmanager
def running(cb: CallbackQuery) -> Iterator[None]:
    """Нажатие обрабатывается; без сообщения — отмечать нечего."""
    key = _key(cb)
    if key is None:
        yield
        return
    _running.setdefault(key, []).append(cb.id)
    try:
        yield
    finally:
        left = _running[key]
        left.remove(cb.id)
        if not left:
            del _running[key]


def earlier(cb: CallbackQuery) -> bool:
    """Под тем же сообщением ещё обрабатывается нажатие, пришедшее раньше этого."""
    key = _key(cb)
    ids = _running.get(key, []) if key is not None else []
    return bool(ids) and ids[0] != cb.id


__all__ = ["earlier", "running"]
