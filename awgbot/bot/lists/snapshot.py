"""snapshot.py — производитель снимка события для хвоста «и ещё N».

Одна схема на все источники (итоги ввода, отчёты, уведомления): список не влез → снимок в хранилище бота
(`store.snaps`) → параметр `/start` `list-snap-<ключ>` для хвоста (`more_link`/`more_line` у текста; метку «-n»
следу и уведомлению ставит `links.mark_new`). Решает, влез ли список, вызывающий — по пределу текста, который
этот список рисует.

Без имени бота снимок не пишется: ссылки в тексте всё равно не будет (`deep_link` без имени даёт текст), а
запись лежала бы в базе зря и занимала место среди снимков чата. Имя — `UiPort.identity().username` (ответ
`getMe` старта): пусто, когда старт его не узнал; отрисовка в Telegram за ним не ходит. Не записался (сбой
базы) — пусто, хвост у текста остаётся текстом.

Функции синхронные над `Db`; из цикла событий — через `Db.run`.
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Sequence
from datetime import datetime, tzinfo

from awgbot.bot.store import Db, snaps
from awgbot.render import links
from awgbot.render import lists as words

KIND = "snap"


def keep(db: Db, username: str, chat: int, title: str, rows: Sequence[str], back: str = "", *,
         n: int | None = None, missing: int = 0, tail_note: str = "", now: datetime, tz: tzinfo) -> str:
    """Параметр `/start` снимка или пусто. `back` — упакованные данные кнопки экрана-источника; `n` — сколько
    элементов на деле (None — по строкам); `missing` — сколько их источник не передал строками; `tail_note` —
    чем кончить строку «… и ещё N — …», когда остаток лежит не в журнале этого бота."""
    if not username:
        return ""
    gap = max(0, int(missing or 0))

    def tail(left: int, cut_here: bool) -> str:
        return words.snap_tail(left, gap, cut_here, tail_note)

    key = snaps.keep(db, int(chat), title, rows, back, n, gap, tail, now=now, tz=tz)
    return links.build(KIND, key=key) if key else ""


def rows_of(items: Iterable[object]) -> list[str]:
    """Строки снимка — каждый элемент `<code>` (адреса, имена): копируются нажатием."""
    return [f"<code>{html.escape(str(x))}</code>" for x in items]


def keep_rows(db: Db, username: str, chat: int, title: str, rows: Sequence[str], back: str, shown: int, *,
              now: datetime, tz: tzinfo) -> str:
    """Готовые строки (HTML) снимком, только если их больше, чем текст показал (`shown`); иначе — пусто."""
    if len(rows) <= shown:
        return ""
    return keep(db, username, chat, title, rows, back, now=now, tz=tz)


__all__ = ["KIND", "keep", "keep_rows", "rows_of"]
