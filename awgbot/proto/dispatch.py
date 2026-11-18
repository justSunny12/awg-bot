"""dispatch.py — диспетчер: имя `модуль.метод` → метод `Api` модуля (договорная часть).

Один у службы хоста и у агента. По порядку: привет, операция и класс клиента, актор, права (`authorize` — до
разбора аргументов, `authorize_args` — после), разбор аргументов по сигнатуре, идемпотентность действия, вызов,
кодирование ответа. Наружу выходит только `ApiError`; исключение исполнителя, которое узнал хук `refuse`, уходит
клиенту его отказом (`serve.Refuse`: `WriteHeld` → отказ порта `Writes.held()`, `HostRefused` → `unavailable{via:
core, …}`); прочее — `internal` с записью в журнал исполнителя.

Ключей API нет: у `Session` нет `key_actor`, привет ключа не принимает. Остальная поверхность — `Call`,
`current_call`, `SHOWN_ONCE`, `add`, `ops`, `fd_arity`, `handle`, `handle_batch`, хук `refuse`, классы времени,
идемпотентность.

Импортируют договоры по имени: `agent/serve.py` — `Dispatcher`; `agent/access/api.py` — `Op`, `Session` (под
`TYPE_CHECKING`: договору нужны только имена типов).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, ContextManager, Final, Mapping

from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.hello import Greeter
from awgbot.proto.idem import IdemStore, Outcome
from awgbot.proto.ops import OpKind


class Session:
    """Соединение глазами исполнителя. Класс клиента задаёт транспорт (по сокету и правам подключившегося), а не
    сам клиент."""

    def __init__(self, client: str) -> None:
        self.client: Final[str] = client
        self.part: str = ""               # что клиент назвал в привете
        self.role: str = ""
        self.adapter: str = ""
        self.greeted: bool = False
        self.lock: Final = threading.Lock()

    def note(self, kind: str) -> bool:
        """Событие, которое вызывает сам клиент (отказ, превышение): счётчик на соединение. Первое ли оно."""
        ...

    def noted(self) -> dict[str, int]:
        ...


@dataclass(frozen=True)
class Op:
    """Зарегистрированная операция: имя, исполнитель, разбор, вид, классы клиентов, потолок класса времени, секрет на
    один показ (под ключом не хранится)."""
    name: str
    fn: Callable[..., Any]
    codec: MethodCodec
    kind: OpKind
    clients: frozenset[str]
    limit_ms: int
    secret: bool = False


SHOWN_ONCE: Final = "shown_once"          # причина `failed`: секрет действия уже показан — повтор его не отдаёт

Authorize = Callable[[Session, "str | None", Op], None]
AuthorizeArgs = Callable[[Session, "str | None", Op, Mapping[str, Any]], None]
Refuse = Callable[[BaseException], "ApiError | None"]


class Dispatcher:
    def __init__(self, *, classes: frozenset[str], primary: frozenset[str], greeter: Greeter | None = None,
                 actor_rules: Mapping[str, tuple[str, ...]] | None = None,
                 authorize: Authorize | None = None, authorize_args: AuthorizeArgs | None = None,
                 idem: IdemStore | None = None,
                 on_act: Callable[[Any, Mapping[str, Any], Outcome], None] | None = None,
                 read_scope: Callable[[], ContextManager[None]] | None = None,
                 refuse: Refuse | None = None) -> None:
        """`classes` — классы клиентов исполнителя; `primary` — кому операция открыта без записи в реестре;
        `actor_rules` — кто какого актора вправе назвать (`None` — акторов нет: служба хоста); `refuse` — хук
        отказов исполнителя (`None` — любое исключение исполнителя — `internal`)."""
        ...

    def add(self, module: str, api: object, impl: object | None = None, *,
            clients: Mapping[str, frozenset[str]] | None = None) -> None:
        """Все операции модуля под именами `модуль.метод` (договор — класс `Api`, исполнитель — `impl`); `clients` —
        классы клиентов по операциям; без записи — только основные классы."""
        ...


__all__ = ["Session", "Op", "SHOWN_ONCE", "Authorize", "AuthorizeArgs", "Refuse", "Dispatcher"]
