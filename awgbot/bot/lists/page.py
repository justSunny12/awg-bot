"""page.py — страницы экрана «весь список».

Строки целиком, жадно: страница — пока видимый текст (шапка, строки и разделители без тегов, с раскрытыми
сущностями) не длиннее 3500 единиц UTF-16, строк не больше 30 и сущностей разметки (`<code>`, ссылки, `<b>`…)
вместе с шапкой и хвостом экрана не больше 90. Запас до 4096 — на расхождение счёта (эмодзи вне BMP — две
единицы) и на будущие строки шапки. Строка длиннее бюджета или с числом сущностей сверх предела (по построению
быть не должно) теряет теги и обрезается «…» — защитно."""
from __future__ import annotations

import html
import re

BUDGET = 3500
MAX_ROWS = 30
# сущности разметки на страницу: предела Bot API не документирует — держим тот, что проверен на «📶 Онлайн»
# (30 строк по 3)
MAX_ENTITIES = 90
_TAGS = re.compile(r"<[^>]+>")
_OPEN = re.compile(r"<(?:a\s|code>|b>|i>|u>|s>|pre>|blockquote>)")


def entities(text: str) -> int:
    """Сколько сущностей разметки откроет текст."""
    return len(_OPEN.findall(text))


def visible(text: str) -> int:
    """Длина видимого текста в единицах UTF-16 (как считает Telegram)."""
    plain = html.unescape(_TAGS.sub("", text))
    return len(plain.encode("utf-16-le")) // 2


def _clip(row: str, room: int) -> str:
    """Защитно: строка длиннее страницы или с лишними сущностями — видимым текстом (теги сняты) до room;
    что-то отрезано — «…» в конце."""
    plain = html.unescape(_TAGS.sub("", row))
    out: list[str] = []
    used = 0
    cut = False
    for ch in plain:
        w = len(ch.encode("utf-16-le")) // 2
        if used + w > room - 1:
            cut = True
            break
        out.append(ch)
        used += w
    return html.escape("".join(out), quote=False) + ("…" if cut else "")


def split(rows: list[str], head_len: int, sep: str = "\n", max_rows: int = MAX_ROWS,
          head_ents: int = 0) -> list[list[str]]:
    """Страницы строк: head_len — видимая длина шапки с её отступом (и хвоста экрана), head_ents — сущности
    разметки шапки и хвоста (входят в предел страницы)."""
    pages: list[list[str]] = []
    cur: list[str] = []
    used, ents = head_len, head_ents
    room = BUDGET - head_len
    gap = visible(sep)
    for row in rows:
        if visible(row) > room or entities(row) > MAX_ENTITIES:
            row = _clip(row, room)
        w = visible(row) + (gap if cur else 0)
        e = entities(row)
        if cur and (used + w > BUDGET or len(cur) >= max_rows or ents + e > MAX_ENTITIES):
            pages.append(cur)
            cur, used, ents = [], head_len, head_ents
            w = visible(row)
        cur.append(row)
        used += w
        ents += e
    if cur or not pages:
        pages.append(cur)
    return pages


__all__ = ["BUDGET", "MAX_ENTITIES", "MAX_ROWS", "entities", "split", "visible"]
