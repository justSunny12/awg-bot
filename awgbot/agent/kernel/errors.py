"""errors.py — отказы ядра: у каждого кодовое слово причины (`why`) для журнала и сторожей."""
from __future__ import annotations


class KernelError(Exception):
    """Отказ ядра. `why` — кодовое слово причины, текст — строка для журнала."""

    why: str = "kernel"


class SnapshotWriteError(RuntimeError):
    """Запись под чтением-снимком — ошибка программиста: снимок обещает
    читателю неизменную базу, а запись под ним либо тихо ушла бы в коммит, либо
    пропала бы вместе со снимком."""


class MigrateError(KernelError):
    """Переход схемы не состоялся: база осталась как была, процесс не стартует."""

    why = "migrate"


class SchemaAheadError(MigrateError):
    """Номер схемы базы больше числа шагов кода: базу оставил более новый код."""

    why = "schema_ahead"

    def __init__(self, have: int, latest: int) -> None:
        super().__init__("база новее кода — `awg-bot rollback` или обновление "
                         f"(схема базы {have}, код знает {latest})")
        self.have = have
        self.latest = latest


class SchemaPartialError(MigrateError):
    """Таблицы есть, а главной нет: первый старт оборвался посреди создания схемы."""

    why = "schema_partial"

    def __init__(self, tables: int) -> None:
        super().__init__(f"база создана не до конца (таблиц {tables}, таблицы clients нет) — "
                         "восстанови из резервной копии или убери файл базы")
        self.tables = tables


class StepTableError(MigrateError):
    """Таблица шагов кода не по форме: номера не подряд от единицы."""

    why = "step_table"


class StepFailedError(MigrateError):
    """Шаг упал или сам закрыл транзакцию. `cause` — имя причины."""

    why = "step_failed"

    def __init__(self, number: int, title: str, cause: str) -> None:
        super().__init__(f"шаг схемы {number} ({title}) не прошёл: {cause}")
        self.number = number
        self.cause = cause


class StepUnbalancedError(MigrateError):
    """Счётчики шага не сошлись: строк до шага не столько, сколько он учёл."""

    why = "step_unbalanced"

    def __init__(self, number: int, title: str, lines: tuple[str, ...]) -> None:
        super().__init__(f"шаг схемы {number} ({title}): счётчики не сошлись — " + "; ".join(lines))
        self.number = number
        self.lines = lines
