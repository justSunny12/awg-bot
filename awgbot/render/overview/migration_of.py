"""migration_of.py — слова переезда профиля: шапка со счётом его устройств, запись устройства — переехало ли и
когда выходило на связь."""
from __future__ import annotations

from awgbot.render.overview import progress
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e


def header(who: str, done: int, total: int, label: str) -> str:
    """«🚚 Переезд: Ксюша, 1 из 2 устройств»; `who` — готовая разметка."""
    return head(progress.TITLE, meta=[label], value=f"{who}, {progress.of(done, total)}")


def row(name: str, moved: bool, seen: str) -> str:
    """«🟢 Телефон — последнее подключение: 15.09 12:00 (UTC+5)»; ни разу — «⏳ MacBook — ещё не подключалось»;
    `seen` — момент словами показа, пусто — ни разу."""
    tail = f"последнее подключение: {seen}" if seen else "ещё не подключалось"
    return f"{'🟢' if moved else '⏳'} {_e(name)} — {tail}"


__all__ = ["header", "row"]
