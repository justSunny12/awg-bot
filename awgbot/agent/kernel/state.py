"""state.py — шов состояния: таблица «ключ → строка» одного модуля-владельца.

Модуль получает от ядра объект `State` своей таблицы (`st_<модуль>` по записи `[state.*]`
реестра владения) и ничем другим ключи состояния не читает и не пишет. Ключ не из форм этой
таблицы — `ForeignKeyError` (всегда, не только в строгом режиме): чужое состояние не прочтёт и
не запишет никто, кто знает строку ключа. Ключ без записи реестра — `UnownedKeyError` в
строгом режиме (`Base.strict`), иначе строка ошибки журнала и таблица ядра.

Функции по соединению (`get(con, …)`, `select`, `keep_only`, `tables()`, `value_sql`,
`event_table`, `StateTable`) остаются — **только** операторам всей базы (журнал резерва, пакет
реплики, слияние копий, шаг схемы 5.x); закрытый перечень их файлов держит сторож
`tests/unit/test_arch_state_seam.py`. Чтений базы прежней раскладки среди них нет: базу прежней
линии ядро не открывает.
"""
from __future__ import annotations

from typing import Final

from .db import Kernel
from .errors import KernelError

FALLBACK: Final = "st_kernel"           # таблица ключа без записи реестра (вне строгого режима)


class UnownedKeyError(KernelError):
    """Ключ состояния без записи в реестре владения (строгий режим). `key` — сам ключ."""

    why = "state_unowned"

    def __init__(self, key: str) -> None: ...

    key: str


class ForeignKeyError(KernelError):
    """Ключ состояния не этой таблицы: модуль обратился к чужому состоянию. `key`, `table`."""

    why = "state_foreign"

    def __init__(self, key: str, table: str) -> None: ...

    key: str
    table: str


class State:
    """Таблица состояния одного владельца. Транзакций не ведёт: пишет в транзакции
    вызывающего, а вне её — открывает свою под именем владельца таблицы (`Kernel.tx(owner=…)`).
    Вид транзакции ставит сам: ключ, который едет второму серверу (`replica = "in"` записи
    реестра), — «данные», прочие — «счётчики».
    Ключ-секрет записи реестра (`secret = [...]`) в строки журнала не попадает."""

    def __init__(self, kernel: Kernel, table: str, *, owner: str, strict: bool = False) -> None:
        """`table` — `st_<модуль>`; `owner` — имя модуля для `Commit.owners`."""

    def get(self, key: str) -> str | None:
        """Значение ключа; нет — `None`."""
        ...

    def has(self, key: str) -> bool:
        ...

    def put(self, key: str, value: str, *, skip_same: bool = False) -> bool:
        """Записать; ответ — была ли запись (`skip_same` — то же значение не пишется)."""
        ...

    def add(self, key: str, value: str) -> None:
        """Записать новый ключ; занят — `sqlite3.IntegrityError` (жребий «кто первый»)."""

    def change(self, key: str, value: str) -> bool:
        """Переписать, только если ключ есть; ответ — был ли."""
        ...

    def delete(self, key: str) -> None:
        ...

    def select(self, prefix: str) -> dict[str, str]:
        """Ключи с началом `prefix` (форма с `N` или `*` реестра) и их значения."""
        ...

    def delete_prefix(self, prefix: str) -> None:
        ...


__all__ = ["FALLBACK", "ForeignKeyError", "State", "UnownedKeyError"]
