"""Окна итогов обновления: сообщения с живой кнопкой «⬅️ В меню» — в пределах чата.

Обновление через несколько ступеней даёт цепочку итогов; живой кнопка должна остаться только на последнем —
иначе в чате столько же «В меню», сколько было ступеней, и все ведут в одно место. Новое окно снимает кнопку у
прежних окон своего чата (тексты остаются: история «какая ступень чем закончилась» ценна), помнится оно одно;
окон чата в таблице не больше `CAP`. Одно событие приходит в чат каждого администратора — окно одного чата
окна другого не трогает.

Итог, пришедший после более нового окна чата (доставка задержалась), кнопку теряет сразу и в таблицу не идёт:
последней живой должна быть кнопка актуального окна. «Новее» — по моменту события окна; наибольший момент
помнится отметкой чата в `ui_meta` (ключ `report:<чат>`) и переживает перезапуск бота.
"""
from __future__ import annotations

from datetime import datetime
from typing import Final

from . import expiry
from .db import Db
from .meta import REPORT

CAP: Final = 20

Window = tuple[int, int]


def _moment(at: str | None) -> datetime | None:
    if not at:
        return None
    try:
        return expiry.parse(at)
    except ValueError:
        return None


def turn(db: Db, chat: int, keep: int | None, at: str, remember: bool = True) -> list[int]:
    """Новое окно `keep` в чате `chat` с моментом события `at`; None — объявлено новое окно без своей кнопки
    (прежние гаснут, помнить нечего). Ответ — сообщения чата, с которых снять кнопку; всё одной транзакцией.

    Окно (и объявление) старше отметки чата — запоздалое: снять только само окно, прежние и отметка не
    трогаются. Иначе — снять у всех прежних окон чата, кроме самого `keep`, помнить `keep`, отметка — не меньше
    `at`. `remember=False` — нажата «В меню» на окне `keep`: запоздалым оно не бывает, снять у всех прочих,
    окна чата забыть, `keep` не помнить. Нечитаемый момент — не запоздалое и отметку не двигает."""
    now = _moment(at)
    mark_key = f"{REPORT}:{int(chat)}"
    with db.tx() as cur:
        row = cur.execute("SELECT value FROM ui_meta WHERE key = ?", (mark_key,)).fetchone()
        mark = _moment(str(row[0]) if row else None)
        if remember and now is not None and mark is not None and now < mark:
            return [keep] if keep is not None else []
        held = [int(m) for (m,) in cur.execute("SELECT message FROM ui_report WHERE chat = ? ORDER BY rowid",
                                               (chat,))]
        cur.execute("DELETE FROM ui_report WHERE chat = ?", (chat,))
        if keep is not None and remember:
            cur.execute("INSERT INTO ui_report (chat, message, at) VALUES (?, ?, ?)", (chat, keep, at))
            cur.execute("DELETE FROM ui_report WHERE chat = ? AND rowid NOT IN "
                        "(SELECT rowid FROM ui_report WHERE chat = ? ORDER BY rowid DESC LIMIT ?)", (chat, chat, CAP))
        if now is not None and (mark is None or now > mark):
            cur.execute("INSERT INTO ui_meta (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (mark_key, at))
    return [m for m in held if m != keep]


def windows(db: Db) -> list[Window]:
    """Окна с живой кнопкой (чат, сообщение), от давних к новым."""
    with db.read() as cur:
        return [(int(c), int(m)) for c, m in cur.execute("SELECT chat, message FROM ui_report ORDER BY rowid")]


__all__ = ["CAP", "Window", "turn", "windows"]
