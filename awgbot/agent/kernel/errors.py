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


class SchemaBehindError(MigrateError):
    """Схема базы старше кода, а шаги здесь не исполняются: их исполняет только
    старт службы — перед ним обновление берёт снимок данных для отката."""

    why = "schema_behind"

    def __init__(self, have: int, latest: int) -> None:
        super().__init__(f"база прежней схемы — сначала запусти сервис (схема базы {have}, код ждёт {latest})")
        self.have = have
        self.latest = latest


class SchemaRevError(MigrateError):
    """Номер схемы базы — последний, а редакция последнего шага не та, что у кода:
    шаг до выпуска дописывался, и базу переделала сборка с другой его редакцией.
    Доделать её нечем — шаг исполняется целиком и один раз."""

    why = "schema_rev"

    def __init__(self, number: int, have: int, want: int) -> None:
        super().__init__(f"база переделана другой сборкой шага схемы {number} (редакция базы {have}, код ждёт {want}) — "
                         "верни установку к прежнему выпуску: `awg-bot rollback` (снимок данных) или восстановление "
                         "из резервной копии")
        self.number = number
        self.have = have
        self.want = want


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


class StepUnownedError(MigrateError):
    """В базе ключи состояния, которых нет в реестре владения: раскладывать их некуда."""

    why = "state_unowned"

    def __init__(self, number: int, title: str, keys: tuple[str, ...]) -> None:
        shown = ", ".join(keys[:20]) + (f" и ещё {len(keys) - 20}" if len(keys) > 20 else "")
        super().__init__(f"шаг схемы {number} ({title}) не прошёл: ключи состояния без владельца — {shown}")
        self.number = number
        self.keys = keys


class StepUnbalancedError(MigrateError):
    """Счётчики шага не сошлись: строк до шага не столько, сколько он учёл."""

    why = "step_unbalanced"

    def __init__(self, number: int, title: str, lines: tuple[str, ...]) -> None:
        super().__init__(f"шаг схемы {number} ({title}): счётчики не сошлись — " + "; ".join(lines))
        self.number = number
        self.lines = lines
