"""client.py — типизированная заглушка `Api` соседа поверх транспорта.

`remote(Api, "devices", caller)` возвращает объект с теми же методами, что у
`Api` модуля: аргументы кодируются по сигнатуре, вызов уходит транспортом,
ответ разбирается обратно в типы модуля. Проверка типов видит обычный `Api`,
ручных описаний провода нет.
"""
from __future__ import annotations

import contextlib
import contextvars
import inspect
from dataclasses import dataclass
from typing import Any, Callable, Iterator, TypeVar, cast

from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import _KIND_ATTR
from awgbot.proto.transport.base import Caller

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


def _stub(name: str, fn: Callable[..., Any], module: str, caller: Caller,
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
        wire, got = caller.call(op, codec.encode_params(values), actor=actor() if actor is not None else None,
                                idem=opts.idem, dl=opts.dl, fds=fds)
        if codec.fd_result:
            return got[codec.decode_result(wire)]
        return codec.decode_result(wire)

    call.__name__ = name
    return call


def remote(api: type[T], module: str, caller: Caller, *,
           actor: Callable[[], str | None] | None = None) -> T:
    """Заглушка `Api` модуля `module` у соседа. `actor` — кто действует (у
    клиентов агента); у клиентов core актора нет."""
    members: dict[str, Any] = {}
    for name, fn in inspect.getmembers(api, inspect.isfunction):
        if name.startswith("_"):
            continue
        if getattr(fn, _KIND_ATTR, None) not in ("read", "act"):
            raise TypeError(f"{module}.{name}: у операции нет вида — @read или @act")
        members[name] = staticmethod(_stub(name, fn, module, caller, actor))
    if not members:
        raise TypeError(f"{module}: у Api нет операций")
    return cast(T, type(f"Remote{api.__name__}", (), members)())
