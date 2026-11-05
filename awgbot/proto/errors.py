"""errors.py — коды отказов провода.

Отказ — код словом и аргументы причины, не фраза: текст для человека рисует
клиент. Стандартные коды JSON-RPC 2.0 и свои −32010…−32029.
"""
from __future__ import annotations

from typing import Final, Mapping

JsonData = Mapping[str, object]

CODES: Final[dict[str, int]] = {
    "parse": -32700,          # строка не разбирается как JSON
    "frame": -32600,          # JSON есть, кадра нет
    "unknown_op": -32601,     # операции с таким именем нет
    "invalid": -32602,        # аргумент или ответ не прошёл типы и пределы
    "internal": -32603,       # сбой исполнителя: подробности — в его журнале
    "busy": -32010,           # ресурс занят, повтор имеет смысл
    "denied": -32011,         # классу клиента или актору нельзя
    "stale": -32012,          # состояние ушло вперёд: перечитать и повторить
    "failed": -32013,         # действие не удалось по предметной причине
    "unavailable": -32014,    # сосед или внешняя сторона не отвечает
    "version": -32015,        # версии или отпечатки поставки частей разошлись
    "timeout": -32016,        # потолок времени вызова истёк
    "conflict": -32017,       # ключ идемпотентности занят другим запросом
    "limit": -32018,          # потолок размера или числа
}
NAMES: Final[dict[int, str]] = {num: name for name, num in CODES.items()}


class ApiError(Exception):
    """Единственное исключение, выходящее из `Api` наружу."""

    def __init__(self, name: str, data: JsonData | None = None) -> None:
        if name not in CODES:
            raise ValueError(f"нет кода отказа {name!r}")
        super().__init__(name)
        self.name: Final[str] = name
        self.code: Final[int] = CODES[name]
        self.data: Final[dict[str, object]] = dict(data or {})
        self.ident: int | None = None      # номер запроса, если отказ кадра удалось привязать к нему

    def __repr__(self) -> str:
        return f"ApiError({self.name!r}, {self.data!r})"

    @classmethod
    def from_wire(cls, code: object, message: object, data: object) -> "ApiError":
        """Отказ с провода: незнакомый код — `internal` с исходными значениями."""
        name = NAMES.get(code) if isinstance(code, int) and not isinstance(code, bool) else None
        payload = dict(data) if isinstance(data, dict) else {}
        if name is None:
            payload = {"code": code, "message": message, **payload}
            name = "internal"
        return cls(name, payload)


class RemoteError(ApiError):
    """Отказ соседа, пришедший по проводу в ответ на свой вызов.

    Отдельный вид, чтобы отказ чужого звена не ушёл клиенту как собственный:
    метод, который не разобрал `RemoteError` сам, получает у диспетчера
    `unavailable` с пометкой звена. Хочешь передать причину дальше — поймай и
    подними свой `ApiError`."""

    def __init__(self, name: str, data: JsonData | None = None, *, via: str = "") -> None:
        super().__init__(name, data)
        self.via: Final[str] = via


PATH_MAX: Final = 160       # путь до места в отказе: имена полей клиента в нём не длиннее этого


def invalid(path: str, why: str, want: str | None = None) -> ApiError:
    """Отказ разбора значения: где (`path`), почему (`why` — кодовое слово) и,
    если есть, чего ждали (`want`). Текст для человека рисует клиент."""
    data: dict[str, object] = {"path": path if len(path) <= PATH_MAX else "…" + path[1 - PATH_MAX:], "why": why}
    if want is not None:
        data["want"] = want
    return ApiError("invalid", data)
