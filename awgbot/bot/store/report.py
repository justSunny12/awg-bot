"""Окна итогов обновления: сообщения с живой кнопкой «⬅️ В меню».

Обновление через несколько ступеней даёт цепочку итогов; живой кнопка должна остаться только на последнем —
иначе в чате столько же «В меню», сколько было ступеней, и все ведут в одно место. Новое окно снимает кнопку у
всех прежних (тексты остаются: история «какая ступень чем закончилась» ценна), помнится оно одно; окон в
таблице не больше `CAP`.

Итог, пришедший после более нового окна (доставка задержалась), кнопку теряет сразу и в таблицу не идёт:
последней живой должна быть кнопка актуального окна. «Новее» — по моменту события окна; наибольший момент
помнится отметкой в `ui_meta` и переживает перезапуск бота.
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


def turn(db: Db, keep: Window | None, at: str) -> list[Window]:
    """Новое окно `keep` (чат, сообщение) с моментом события `at`; None — объявлено новое окно без своей кнопки
    (прежние гаснут, помнить нечего). Ответ — сообщения, с которых снять кнопку; всё одной транзакцией.

    Окно старше отметки — запоздалое: снять только его, прежние и отметка не трогаются. Иначе — снять у всех
    прежних, кроме самого `keep`, помнить `keep`, отметка — не меньше `at`. Нечитаемый момент — не запоздалое
    и отметку не двигает."""
    now = _moment(at)
    with db.tx() as cur:
        row = cur.execute("SELECT value FROM ui_meta WHERE key = ?", (REPORT,)).fetchone()
        mark = _moment(str(row[0]) if row else None)
        if keep is not None and now is not None and mark is not None and now < mark:
            return [keep]
        held = [(int(c), int(m)) for c, m in cur.execute("SELECT chat, message FROM ui_report ORDER BY rowid")]
        cur.execute("DELETE FROM ui_report")
        if keep is not None:
            cur.execute("INSERT INTO ui_report (chat, message, at) VALUES (?, ?, ?)", (keep[0], keep[1], at))
            cur.execute("DELETE FROM ui_report WHERE rowid NOT IN "
                        "(SELECT rowid FROM ui_report ORDER BY rowid DESC LIMIT ?)", (CAP,))
        if now is not None and (mark is None or now > mark):
            cur.execute("INSERT INTO ui_meta (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (REPORT, at))
    return [w for w in held if w != keep]


def windows(db: Db) -> list[Window]:
    """Окна с живой кнопкой, от давних к новым."""
    with db.read() as cur:
        return [(int(c), int(m)) for c, m in cur.execute("SELECT chat, message FROM ui_report ORDER BY rowid")]


__all__ = ["CAP", "Window", "turn", "windows"]
