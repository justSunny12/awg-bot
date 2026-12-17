"""errors.py — коды отказов провода.

Отказ — код словом и аргументы причины, не фраза: текст для человека рисует
клиент. Стандартные коды JSON-RPC 2.0 и свои −32010…−32029.

Причины (`data.why`) — закрытые перечни у своего владельца: провода, ядра агента и клиента
соединения бота с агентом — таблица `WIRE_WHY` этого файла; службы хоста — `core/model.py`;
модуля агента — его `model.py`; бота как исполнителя порта интерфейса — `bot/api.py` `WHY`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.proto.types import Max, SysText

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

# Причины отказов, которые поднимают сам провод (`proto/**`: кадр, кодек, диспетчер, привет,
# исполнители, транспорт), ядро агента (`agent/kernel/**`) и клиент соединения бота с агентом
# (`bot/agent.py`), — по виду отказа. Типом слова не
# служат нигде (данные отказа — словарь), поэтому перечень — данные: его сверяют в обе стороны с
# местами подъёма и с читателями, решающими по слову (повтор, «исход не узнан»), — опечатка в
# одном месте иначе молча меняет поведение другого.
WIRE_WHY: Final[Mapping[str, frozenset[str]]] = {
    "frame": frozenset({
        "meta", "meta_extra", "actor", "idem", "dl", "rid", "fds", "message", "jsonrpc", "id", "request_extra",
        "method", "params", "result_xor_error", "response_extra", "error", "response_id", "batch_size", "batch",
        "fd_in_batch", "hello_in_batch", "hello_not_request", "fds_short", "fds_unclaimed", "fd_in_notice",
        "result_fd", "to",
    }),
    "invalid": frozenset({
        # кодек
        "type", "shape", "model", "key", "not_listed", "extra_field", "missing_field", "extra_arg", "missing_arg",
        "above_max", "below_min", "fd",
        # диспетчер и привет
        "fd_signature", "no_such_fd", "fd_in_batch", "word",
    }),
    "internal": frozenset({"not_json", "result_signature", "idem_outcome"}),
    "denied": frozenset({"class", "actor", "part", "hello"}),
    "busy": frozenset({"read_scope", "executor", "running", "in_flight", "db", "pool"}),
    "conflict": frozenset({"idem"}),
    "failed": frozenset({"interrupted", "shown_once"}),
    "unavailable": frozenset({"closed", "closing", "connect", "unsent", "io", "absent", "fds", "write"}),
    "timeout": frozenset({"line"}),
    "limit": frozenset({"line", "containers", "batch_size", "fds"}),
}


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

    def copy(self) -> "ApiError":
        """Тот же отказ ещё одному запросу (пачке — каждому номеру свой объект)."""
        return ApiError(self.name, self.data)

    def pair(self) -> tuple[str, dict[str, object]]:
        """Код и данные без исключения и его стека — для хранения исхода."""
        return self.name, dict(self.data)

    def from_neighbour(self) -> "ApiError":
        """Отказ кадра, пришедший от соседа, — в отличие от найденного у себя: помечен `remote`."""
        return ApiError(self.name, {**self.data, "remote": True})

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

    @classmethod
    def of(cls, error: ApiError, via: str) -> "RemoteError":
        """Отказ вызова соседа `via` с кодом и данными `error`."""
        return cls(error.name, error.data, via=via)


# Вид отказа службы хоста — имя отказа провода. `limit` — ответ или вход больше предела договора
# («уменьши запрос»); `stale` — поколение не новее принятого («перечитай и повтори»).
HostCode = Literal["unavailable", "busy", "invalid", "failed", "timeout", "denied", "limit", "stale"]


@dataclass(frozen=True)
class HostRefusal:
    """Отказ службы хоста. `op` — операция службы хоста («update.apply»); `code` — вид отказа;
    `why` — её код причины из закрытых перечней `core/model.py` (`BusyWhy`, `UnavailableWhy`,
    `FailedWhy`, `InvalidWhy`, `DeniedWhy`, `LimitWhy`, `TimeoutWhy`), либо слово провода
    (`WIRE_WHY`), либо имя отказа вне видов службы хоста (`internal`, `version`, `frame`, …) —
    тогда `code = unavailable`; пусто — не назван; `detail` — текст
    ошибки системы (слово errno, хвост вывода программы): показывается отдельной обрезанной
    строкой, решений по нему нет; `path` — файл хоста, который служба хоста назвала в данных
    отказа (`failed{why: read | write, path}`: какой конфиг не прочитан при выгрузке копии, какой
    файл не записан); пусто — не назван; `kind` — вид идущего задания у `busy{why: job, kind}` (перечень
    видов `core/job/model.py`, `JobKind`); пусто — не назван или вид не из перечня."""
    op: Annotated[str, Max(64)]
    code: HostCode
    why: Annotated[str, Max(64)] = ""
    detail: SysText = ""
    path: Annotated[str, Max(4096)] = ""
    kind: Annotated[str, Max(64)] = ""


def clip(text: object, limit: int = 64) -> str:
    """Имя или значение с провода для данных отказа: обрезано и записывается
    в строку провода (непарный суррогат заменён) — отказ обязан уйти."""
    return str(text)[:limit].encode("utf-8", "replace").decode("utf-8")


PATH_MAX: Final = 160       # путь до места в отказе: имена полей клиента в нём не длиннее этого


def invalid(path: str, why: str, want: str | None = None) -> ApiError:
    """Отказ разбора значения: где (`path`), почему (`why` — кодовое слово) и,
    если есть, чего ждали (`want`). Текст для человека рисует клиент."""
    place = clip(path if len(path) <= PATH_MAX else "…" + path[1 - PATH_MAX:], PATH_MAX)
    data: dict[str, object] = {"path": place, "why": why}
    if want is not None:
        data["want"] = want
    return ApiError("invalid", data)
