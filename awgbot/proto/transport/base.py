"""base.py — общее у транспортов: вызывающая сторона, канал строк, отказ соседа.

`Caller` — синхронный вызов операции соседа (код агента синхронный и идёт в
потоках). `Link` — канал строк с приложенными дескрипторами, поверх которого
работает соединение (`peer.py`).

Любой отказ вызова соседа — `RemoteError` с именем его части: метод, который
зовёт соседа изнутри своей операции и не разобрал отказ сам, отдаст своему
клиенту `unavailable`, а не чужой код и чужие данные.
"""
from __future__ import annotations

import os
from typing import Any, Mapping, Protocol, Sequence

from awgbot.proto import frame
from awgbot.proto.errors import ApiError, RemoteError

Result = tuple[Any, list[int]]          # ответ провода и дескрипторы при нём
BatchCall = tuple[str, Mapping[str, Any]]


class Caller(Protocol):
    """Синхронный вызов операции: аргументы и ответ — в форме провода.
    Любой отказ — `RemoteError`."""

    @property
    def via(self) -> str:
        """Имя части исполнителя: оно стоит в отказах вызова."""

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result: ...


class Link(Protocol):
    """Канал строк с приложенными дескрипторами."""

    async def read(self) -> bytes | None:
        """Следующая строка без перевода; `None` — канал закрыт."""
    def take_fds(self, n: int) -> list[int]:
        """Снять `n` пришедших дескрипторов; меньше — отказ `frame`, ничего не сняв."""
    def pending_fds(self) -> int:
        """Сколько пришедших дескрипторов ещё никем не снято."""
    def drop_fds(self) -> None:
        """Закрыть все пришедшие и не снятые дескрипторы."""
    def idle(self) -> bool:
        """В буфере нет ни одного принятого байта: всё пришедшее разобрано."""
    async def write(self, line: bytes, fds: Sequence[int] = ()) -> None: ...
    def close(self) -> None: ...


def as_remote(error: ApiError, via: str) -> RemoteError:
    return error if isinstance(error, RemoteError) else RemoteError(error.name, error.data, via=via)


def check_outgoing(method: str, fds: Sequence[int], via: str) -> None:
    """То, что кадр или ядро заведомо не примут, отвергается до отправки."""
    if not frame.valid_method(method):
        raise RemoteError("frame", {"why": "method"}, via=via)
    for fd in fds:
        try:
            os.fstat(fd)
        except OSError:
            raise RemoteError("invalid", {"path": "$", "why": "fd"}, via=via) from None
