"""client.py — вызывающая сторона к службе хоста: один объект на процесс агента.

Берут клиента только стороны хоста модулей (`agent/<модуль>/_host/core.py`; сторож — закрытый
перечень импортёров `kernel.host`). Агент импортирует из службы хоста только договоры
`awgbot.core.<модуль>.api`, `.model`, общий `awgbot/core/model.py` (исход `Ran[H]`: агент решает по
`end`, `how`, `why`, `warns`, вывод не разбирает) и — только вход процесса `agent/main.py` —
`awgbot/core/guest.py` (сборка службы хоста для зоны). Модульного глобала, `use()` и чтения
`config.GUEST` нет: подставной клиент тестам — аргументом (`tests/corekit.core_over`).
"""
from __future__ import annotations

import functools
import os
import threading
from typing import TYPE_CHECKING, Any, Callable, Final, TypeVar, cast

from awgbot.common import callers
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.base import Caller
from awgbot.proto.transport.patient import Patient
from awgbot.proto.transport.pool import Pool
from awgbot.proto.transport.sync import SyncClient

from .errors import HostRefused, refusal

if TYPE_CHECKING:
    from awgbot.core.guest import GuestHost

T = TypeVar("T")

CONNECTIONS = 4                       # соединений обычных вызовов
VIA: Final = "core"
OWN_PARTS: Final = frozenset({"open"})   # классы службы хоста по юниту, которые здороваются своей частью
GUEST_MODULES: Final = ("iface", "fw", "route", "host")     # модули сборки службы хоста для зоны


def own_part(pid: int | None = None) -> str:
    """Часть, которой процесс здоровается со службой хоста: класс, который она выдаст ему по юниту
    (`common.callers.unit_class`), если это класс со своей частью (`open`), иначе — `agent`. Права это
    не даёт и не отнимает: класс служба хоста считает сама по юниту, который назвало ядро ОС; часть не
    по классу — отказ `denied`."""
    got = callers.unit_class(callers.unit_of(os.getpid() if pid is None else pid))
    return got if got in OWN_PARTS else "agent"


class _Refusing:
    """Договор модуля службы хоста, чей любой отказ — `HostRefused` (одна форма у всех модулей)."""

    def __init__(self, target: object, module: str) -> None:
        self._target: Final = target
        self._module: Final = module

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._target, name)
        if not callable(attr):
            return attr
        op = f"{self._module}.{name}"

        @functools.wraps(attr)
        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return attr(*args, **kwargs)
            except RemoteError as e:
                raise HostRefused(refusal(op, e)) from None
            except ApiError as e:                       # исполнитель зоны в процессе отвечает отказом провода
                raise HostRefused(refusal(op, RemoteError.of(e, VIA))) from None
        return call


class _Absent:
    """Модуль службы хоста, которого нет в сборке зоны: любой вызов — `denied{why: class}`."""

    def __init__(self, module: str) -> None:
        self._module: Final = module

    def __getattr__(self, name: str) -> Any:
        op = f"{self._module}.{name}"

        def call(*args: Any, **kwargs: Any) -> Any:
            raise HostRefused(refusal(op, RemoteError("denied", {"why": "class"}, via=VIA)))
        return call


class HostClient:
    """Клиент службы хоста. Перезапуск службы хоста вызов пережидает
    (`proto/transport/patient.py`); частью в привете называет ту, что служба хоста разрешит
    классу процесса по его юниту (класс `agent`)."""

    def __init__(self, make: Callable[[str, type[Any], bool], object], close: Callable[[], None]) -> None:
        """Собирают `connect` и `local`: `make(модуль, Api, длинное)` — исполнитель договора."""
        self._make: Final = make
        self._close: Final = close
        self._lock: Final = threading.Lock()
        self._stubs: dict[tuple[str, bool], object] = {}

    def _stub(self, module: str, api: Callable[..., T], waiting: bool) -> T:
        with self._lock:
            got = self._stubs.get((module, waiting))
            if got is None:
                # `api` — класс-протокол договора (см. `of`): заглушке провода он и нужен классом
                contract = cast("type[Any]", api)
                got = self._stubs[(module, waiting)] = _Refusing(self._make(module, contract, waiting), module)
        return cast(T, got)

    @classmethod
    def connect(cls, path: str, *, connections: int = CONNECTIONS) -> "HostClient":
        """Над сокетом службы хоста (сервер, шлюз). Сверх `connections` — одно отдельное
        соединение под длинное чтение (`iface.conf_wait`, срок 10 с): ожидание не занимает соединений обычных вызовов."""
        part = own_part()
        calls: Caller = Patient(Pool(lambda: SyncClient(path, part=part, via=VIA), connections, via=VIA))
        long: Caller = Patient(SyncClient(path, part=part, via=VIA))

        def make(module: str, api: type[Any], waiting: bool) -> object:
            return remote(api, module, long if waiting else calls)

        def close() -> None:
            # у вызывающих сторон провода закрытия нет — соединения закрываются с процессом; что умеет
            # закрыться само, закрывается сейчас
            for caller in (calls, long):
                shut = getattr(caller, "close", None)
                if callable(shut):
                    try:
                        shut()
                    except OSError:
                        pass
        return cls(make, close)

    @classmethod
    def local(cls, guest: "GuestHost") -> "HostClient":
        """Над сборкой службы хоста для зоны — гостевой экземпляр (`core/guest.py::build`): те
        же договоры `iface`, `fw`, `host`, `route` в своём процессе, без сокета. Модуля службы
        хоста нет в сборке зоны — `HostRefused(denied{why: class})`. Сторона хоста модуля агента
        у гостя та же, что у сервера."""
        def make(module: str, api: type[Any], waiting: bool) -> object:
            return getattr(guest, module) if module in GUEST_MODULES else _Absent(module)
        return cls(make, lambda: None)

    def of(self, module: str, api: Callable[..., T]) -> T:
        """Договор модуля службы хоста (`awgbot.core.<модуль>.api.Api`): заглушка по сокету
        либо исполнитель сборки зоны. Отказ любого вызова — `HostRefused`. `api` — класс-протокол
        договора как есть (`client.of("iface", iface_api.Api)`): ответ — объект этого протокола.
        Параметр назван вызываемым, а не `type[T]`: протокол — не конкретный класс, и проверка
        типов отвергла бы такой вызов на каждой стороне хоста; создавать его клиент не станет."""
        return self._stub(module, api, False)

    def waiting(self, module: str, api: Callable[..., T]) -> T:
        """То же по отдельному соединению длинного чтения (у процесса — один такой вызов за раз:
        его держит долгая задача стороны хоста `peers`)."""
        return self._stub(module, api, True)

    def close(self) -> None:
        self._close()


__all__ = ["CONNECTIONS", "HostClient", "own_part"]
