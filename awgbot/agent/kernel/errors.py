"""errors.py — отказы ядра: у каждого кодовое слово причины (`why`) для журнала и сторожей.

Текст исключения — строка журнала процесса (и терминала при отказе старта), не слова для
чата: в данные отказа операции и в события он не идёт. Перенос без правки, кроме `WriteHeld`, `WriteBusy`
(отказ замка записи, где бы его ни просили, — без трассы, текст свой) и `SchemaForeignError` (базы прежней линии
ядро не открывает)."""
from __future__ import annotations


class KernelError(Exception):
    """Отказ ядра. `why` — кодовое слово причины, текст — строка для журнала."""

    why: str = "kernel"


class SnapshotWriteError(RuntimeError):
    """Запись под чтением-снимком — ошибка программиста: снимок обещает
    читателю неизменную базу, а запись под ним либо тихо ушла бы в коммит, либо
    пропала бы вместе со снимком."""


class WriteHeld(KernelError):
    """Запись отвергнута сторожем записи базы: решения этой базы сейчас пишет не этот процесс
    (временный триггер владельца сторожа ответил `RAISE(ABORT, db.GUARD_TOKEN)`). Внешняя
    транзакция откатана. Данных не несёт: кто пишет и что ответить клиенту, знает владелец
    положения сервера (порт `wiring.Writes`). Тело модуля его не ловит — отказ клиенту отдаёт хук
    диспетчера `refuse`; такт, в котором он поднялся, считается пропущенным, а не упавшим."""

    why = "write_held"


class WriteBusy(KernelError):
    """Замок записи не взят за срок ожидания: пишет другое соединение. Поднимается там, где замок просят, —
    на `BEGIN IMMEDIATE` (тело рамки не исполнялось) и на первой записи транзакции без `immediate` (тело оборвано
    на ней); в обоих случаях этой транзакцией ничего не записано. Данных не несёт. Такт, в котором он поднялся,
    считается сбившимся (счёт и повтор — по правилу сбоя), но строка журнала одна и без трассы: это очередь к
    базе, а не поломка кода. Причина (`__cause__`) — исходная ошибка базы."""

    why = "write_busy"

    def __init__(self) -> None:
        super().__init__("база занята другим писателем")


class DbFileError(KernelError):
    """Файл базы целиком (`wholedb`) не читается или снимок в файл не снялся: нет файла, не база, чужая схема,
    отказ запроса. Текст — строка журнала от базы."""

    why = "db_file"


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


class SchemaForeignError(MigrateError):
    """Номера схемы нет, а таблицы и главная таблица есть: база прежней линии (до 5.0.0). Ядро
    её не открывает и не переделывает — данные 4.2.x переносит программа переноса, строя новую
    базу рядом."""

    why = "schema_foreign"

    def __init__(self) -> None:
        super().__init__("база не схемы 5.x — открыть её может только программа переноса 4.2.x → 5.0.0; "
                         "либо восстанови резервную копию 5.x")


class SchemaPartialError(MigrateError):
    """Таблицы есть, а главной нет: первый старт оборвался посреди создания схемы."""

    why = "schema_partial"

    def __init__(self, tables: int) -> None:
        super().__init__(f"база создана не до конца (таблиц {tables}, таблицы clients нет) — "
                         "восстанови из резервной копии или убери файл базы")
        self.tables = tables


class StepTableError(MigrateError):
    """Таблица шагов кода не по форме: номера не подряд от `migrate.BASE + 1`."""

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
