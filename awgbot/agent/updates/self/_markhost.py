"""_markhost.py — что меткам установки нужно от хоста и прежнего слоя.

Файлы каталога данных (`Files`: чтение, запись атомарно и JSON, удаление, жив ли
процесс по номеру), установка и настройки (`Conf`: каталог данных, установленная
версия, окно сторожа, «сейчас» строкой хранения) и служба хоста (`Core`:
фиксация по отметке жизни, есть ли на что откатиться). Метки — функции модуля
с прежними именами и подписями (их зовут команды, планировщик и сторона набора
на шлюзе), поэтому порт у них один на процесс: его ставит прежний путь модуля
при импорте (`wire`). Каждая операция исполняется в момент вызова — подмены
настроек, часов и модулей файлов в тестах доходят до тела.

Отказы — как у прежних функций: ОС — `OSError` (нет файла — `FileNotFoundError`),
JSON не читается — `ValueError`, служба хоста — `UpdateError` словами.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class StateDb(Protocol):
    """Состояние «ключ → строка» базы прежнего слоя (digest установки)."""

    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> object: ...


class Files(Protocol):
    def exists(self, path: str) -> bool: ...

    def read_text(self, path: str) -> str:
        """Текст UTF-8 целиком; отказ — `OSError`."""

    def read_dict(self, path: str) -> dict[str, Any]:
        """JSON-объект; нет файла, не читается или не объект — пусто."""

    def load(self, path: str) -> Any:
        """JSON как есть; отказ — `OSError` или `ValueError`."""

    def write_json(self, path: str, value: dict[str, Any]) -> None:
        """Записать JSON на место прежнего; отказ — `OSError`."""

    def write_atomic(self, path: str, text: str) -> None:
        """Записать атомарно (временный файл и переименование); отказ — `OSError`."""

    def remove(self, path: str) -> None:
        """Отказ — `OSError` (нет файла — `FileNotFoundError`)."""

    def signal0(self, pid: int) -> None:
        """Проверить, есть ли процесс (`kill(pid, 0)`): нет — `ProcessLookupError`,
        чужой — `PermissionError`, иное — `OSError`."""


class Conf(Protocol):
    def db_path(self) -> str:
        """Путь базы — каталог меток рядом с ней."""

    def installed(self) -> str: ...

    def setting(self, key: str) -> Any: ...

    def now_iso(self) -> str: ...


class Core(Protocol):
    def alive(self) -> None:
        """`awg-bot __update_guard --alive` у службы хоста; отказ — `UpdateError`."""

    def revert_ready(self) -> bool:
        """`awg-bot __update_revert --check` у службы хоста; не узнать — `UpdateError`."""


@dataclass(frozen=True)
class Host:
    files: Files
    conf: Conf
    core: Core


_host: Host | None = None


def wire(h: Host) -> None:
    """Сборка на прежнем пути — один раз при импорте."""
    global _host
    _host = h


def host() -> Host:
    if _host is None:
        raise RuntimeError("метки установки не собраны: порт хоста ставит awgbot.domain.selfupdate.marks")
    return _host
