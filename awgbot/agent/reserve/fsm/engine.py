"""engine.py — договор движка автоматов резерва: шаг в транзакции, очередь действий, сроки с загрузкой хоста, журнал
переходов.

Свойства (тесты каркаса): переход атомарен (исключение внутри — строка прежняя, действий и событий нет); гонка двух
потоков — один переход; повтор действия по ключу — один эффект; `start` возвращает действия `run` в `wait`; срок той же
загрузки — по `mono`, другой — одно `host_rebooted`; прыжок часов хоста срок не двигает; роль журнала и состояние —
одной фиксацией; `view` пишущую транзакцию не открывает; у каждой строки каждой таблицы — тест-строка; каждое имя
`Emit` — из каталога событий. Таблицы `rsv_machine`, `rsv_effect`, `rsv_trace` (2 000 строк по кругу) — литералом
только в `fsm/store.py`. Конструктор — `Kernel`, `Clock`, выпуск событий ядра, `health.boot`. Исполнение —
`fsm/machines.py::Machines`; события самого движка — `agent_started`, `host_rebooted` (тело — прежний момент срока),
`due` (тело — момент срока), `unpair`; момент входа в состояние и номер перехода ставит движок.
"""
from __future__ import annotations

import sqlite3
from typing import Callable, Protocol, TypeVar

from awgbot.agent.reserve.fsm.table import Due, Event, JrnRoleAfter, MachineKey, MachineSpec, Row

V = TypeVar("V")
Outcome = Event                            # исход действия — событие тому же автомату (`effect_done` и свои имена)


class Store(Protocol):
    """Где лежит строка автомата. Обычная — `rsv_machine`; у `jrn_meta` — таблица `jrn_meta` журнала (роль и
    состояние журнала — одна строка)."""

    def load(self, cur: sqlite3.Cursor, key: MachineKey) -> Row | None: ...

    def save(self, cur: sqlite3.Cursor, row: Row) -> None: ...


class Engine(Protocol):
    def register(self, spec: MachineSpec[object], *, store: Store | None = None,
                 view: Callable[[Row], object] | None = None) -> None:
        """Автомат, его хранилище (по умолчанию `rsv_machine`) и проекция строки для соседей (`views.*View`)."""

    def send(self, machine: MachineKey, event: Event, *, cur: sqlite3.Cursor | None = None) -> str:
        """Один переход — одна транзакция (`BEGIN IMMEDIATE`, владелец `reserve`): строка, охрана, новая строка,
        действия в `rsv_effect`, события в очередь, роль журнала, каскад `Send`, строка `rsv_trace`. Ответ — номер
        сработавшей строки таблицы или пусто («не мой переход»). `cur` — уже открытая транзакция вызывающего (слово
        журнала с данными держателя)."""

    def view(self, kind: type[V], *, cur: sqlite3.Cursor | None = None) -> V:
        """Проекция строки автомата-владельца типа `kind` — единственный способ одному автомату или чтению узнать
        состояние другого."""

    def executor(self, kind: type, run: Callable[[object, str], Outcome | None]) -> None:
        """Исполнитель действий вида `kind` (вторым аргументом — ключ идемпотентности). `None` — исхода нет: действие
        остаётся в очереди до повтора."""

    def journal(self, write: Callable[[sqlite3.Cursor, JrnRoleAfter, str], None]) -> None:
        """Кто пишет роль журнала в транзакции перехода (подпакет журнала): роль после перехода и код факта
        передачи. Переход с ролью без названного писателя — ошибка сборки."""

    def due(self, seconds: float) -> Due:
        """Срок через `seconds` секунд — момент, отметка монотонных часов и нынешняя загрузка хоста: сборщикам
        фактов автоматов (в охранах и действиях таблиц часов нет)."""

    def start(self) -> None:
        """Шаг старта модуля, до открытия диспетчера: действия `run` → `wait`; каждому автомату — `agent_started`;
        сменилась загрузка хоста — автоматам со сроком `host_rebooted{was}`; затем `start:*` события таблиц."""

    def tick(self) -> None:
        """Наступившие сроки — событием `due`; очередь действий — к исполнению (пул, таймаут по виду действия)."""

    def clear_pair(self, cur: sqlite3.Cursor) -> None:
        """Удаление пары: каждому автомату `unpair` — строку меняет её владелец, одной фиксацией."""

    def rows(self) -> tuple[Row, ...]:
        """Строки всех автоматов — терминалу (`reserve.machines`) и сторожу обновления без агента."""

    def trace(self, last: int) -> tuple[tuple[str, MachineKey, str, str, str, int], ...]:
        """Последние переходы: (момент, автомат, откуда, событие, куда, номер перехода)."""


__all__ = ["Engine", "Outcome", "Store", "V"]
