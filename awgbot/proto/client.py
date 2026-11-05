"""client.py — типизированная заглушка `Api` соседа поверх транспорта.

`remote(Api, "devices", caller, via="agent")` возвращает объект с теми же
методами, что у `Api` модуля: аргументы кодируются по сигнатуре, вызов уходит
транспортом, ответ разбирается обратно в типы модуля. Проверка типов видит
обычный `Api`, ручных описаний провода нет.

Отказ соседа приходит как `RemoteError` с именем звена: метод, который зовёт
соседа изнутри своей операции и не разобрал отказ сам, отдаст своему клиенту
`unavailable`, а не чужой код и чужие данные.
"""
from __future__ import annotations

import contextlib
import contextvars
import inspect
from dataclasses import dataclass
from typing import Any, Callable, Iterator, TypeVar, cast

from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import ops_of
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.base import Caller
from awgbot.proto.transport.fds import close_all

T = TypeVar("T")


@dataclass(frozen=True)
class Options:
    """Служебное к ближайшим вызовам: ключ идемпотентности и потолок времени."""
    idem: str | None = None
    dl: int | None = None


_options: contextvars.ContextVar[Options] = contextvars.ContextVar("awgbot_call_options", default=Options())


@contextlib.contextmanager
def options(*, idem: str | None = None, dl: int | None = None) -> Iterator[None]:
    """`with options(idem="c:88:412:7"): devices.add(…)` — действие под ключом."""
    token = _options.set(Options(idem, dl))
    try:
        yield
    finally:
        _options.reset(token)


def _stub(name: str, fn: Callable[..., Any], module: str, caller: Caller, via: str,
          actor: Callable[[], str | None] | None) -> Callable[..., Any]:
    codec = MethodCodec(fn, owner=module)
    signature = inspect.signature(fn)
    op = f"{module}.{name}"

    def call(*args: Any, **kwargs: Any) -> Any:
        bound = signature.bind(None, *args, **kwargs)            # None — на месте self
        values = {k: v for k, v in bound.arguments.items() if k != "self"}
        fds = [values[p] for p in codec.fd_params]
        for index, p in enumerate(codec.fd_params):
            values[p] = index
        opts = _options.get()
        wire_params = codec.encode_params(values)
        try:
            wire, got = caller.call(op, wire_params, actor=actor() if actor is not None else None,
                                    idem=opts.idem, dl=opts.dl, fds=fds)
        except RemoteError:
            raise
        except ApiError as e:
            raise RemoteError(e.name, e.data, via=via) from None
        if not codec.fd_result:
            close_all(got)                                       # дескрипторов при таком ответе быть не должно
            return codec.decode_result(wire)
        index = codec.decode_result(wire)
        if index >= len(got):
            close_all(got)
            raise RemoteError("frame", {"why": "дескриптора при ответе нет"}, via=via)
        close_all(fd for i, fd in enumerate(got) if i != index)
        return got[index]

    call.__name__ = name
    return call


def remote(api: type[T], module: str, caller: Caller, *, via: str,
           actor: Callable[[], str | None] | None = None) -> T:
    """Заглушка `Api` модуля `module` у соседа. `via` — имя его части (`core`,
    `agent`, `bot`): оно стоит в отказах. `actor` — кто действует (у клиентов
    агента); у клиентов core актора нет."""
    members = {name: staticmethod(_stub(name, fn, module, caller, via, actor))
               for name, fn in ops_of(api, module).items()}
    return cast(T, type(f"Remote{api.__name__}", (), members)())
