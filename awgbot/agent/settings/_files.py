"""_files.py — что модуль settings берёт от настроек процесса ядра (`kernel.conf.Files`).

Один объект на процесс: модулям он `Conf`, модулю settings — ещё и `Table` (принятые значения) и
писатель любого объявленного ключа: запись операцией `set` идёт тем же писателем, что запись
владельца (атомарно, комментарии и порядок файла целы); `drop` снимает ключ из файла (откат записи
настроек от сервера AWG: ключа прежде не было — его снова нет), `memo` и `revert` — откат этой записи
(файл — как лежал, действующее — как было). Сверх протоколов ядра модуль зовёт
`on_put` (своя запись владельца — сигнал интерфейсам и повод планировщику), `zone_by` (пояс показа
— из `settings.zone`) и читает `self_writing` (наблюдатель каталога пропускает свою запись).
"""
from __future__ import annotations

import threading
from typing import Callable, Protocol, TypeVar

from awgbot.agent.kernel.conf import Declared, Table

V = TypeVar("V")


class Files(Table, Protocol):
    def put(self, decl: Declared[V], value: V) -> None: ...

    def drop(self, decl: Declared[V]) -> bool: ...

    def memo(self, decl: Declared[V]) -> object: ...

    def revert(self, decl: Declared[V], found: bool, held: object, memo: object) -> None: ...

    def on_put(self, fn: Callable[[str], None]) -> None: ...

    def zone_by(self, zone: Callable[[], str]) -> None: ...

    @property
    def self_writing(self) -> threading.Event: ...


def unwritable_line(e: OSError) -> int:
    """Строка файла, на которой запись отказала (разбор файла, правленного руками); 0 — неизвестна."""
    mark = getattr(e.__cause__, "problem_mark", None)
    try:
        line = int(getattr(mark, "line", -1)) + 1
    except (TypeError, ValueError):
        return 0
    return max(0, line)


__all__ = ["Files", "unwritable_line"]
