"""errors.py — отказ чтения установки 4.2.0."""
from __future__ import annotations

from typing import Literal

# missing — файла нет, empty — файл пуст, unreadable — не читается или испорчен, changed — сменился, пока его читали
Why = Literal["missing", "empty", "unreadable", "changed"]


class SourceError(Exception):
    """Не прочитано: `what` — путь или таблица, `why` — причина, `code` — имя ошибки SQLite или errno.

    Текста чужой ошибки здесь нет намеренно: SQLite и разборщики цитируют в нём значение из данных, а среди них
    ключи и пароли. Бросается `from None` — по той же причине."""

    def __init__(self, what: str, why: Why, code: str = "") -> None:
        super().__init__(f"{what}: {why}" + (f" ({code})" if code else ""))
        self.what = what
        self.why: Why = why
        self.code = code


# value — значение не той формы, refused — база или диск отказали, exists — файл выхода уже есть
NotMoved = Literal["value", "refused", "exists"]


class MoveError(Exception):
    """Не перенесено: `what` — таблица с колонкой или путь, `why` — причина, `code` — имя ошибки SQLite или errno,
    либо номер строки. Значений нет — по той же причине, что у `SourceError`."""

    def __init__(self, what: str, why: NotMoved, code: str = "") -> None:
        super().__init__(f"{what}: {why}" + (f" ({code})" if code else ""))
        self.what = what
        self.why: NotMoved = why
        self.code = code
