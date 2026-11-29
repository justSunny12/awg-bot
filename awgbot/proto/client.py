"""client.py — типизированная заглушка `Api` соседа поверх транспорта.

`remote(Api, "devices", caller)` возвращает объект с теми же методами, что у
`Api` модуля: аргументы кодируются по сигнатуре, вызов уходит транспортом,
ответ разбирается обратно в типы модуля. Проверка типов видит обычный `Api`,
ручных описаний провода нет. Операций, помеченных `local` (`proto/ops.py`), у
заглушки нет: по проводу их не зовут, и кодек над их типами не строится.

`aremote` — то же для кода в цикле событий: методы — корутины с подписью
метода `Api`, синхронный вызов транспорта идёт в нити (`asyncio.to_thread`),
и цикл событий его не ждёт. У каждого её метода есть `.call(…)` — тот же
вызов, собранный по сигнатуре, но не отправленный: элемент пачки.

Потолок времени вызова — по классу времени операции (`@read` — 5 с, `@act` —
60 с, `@act(time="script")` — 120 с), если вызывающий не назвал свой через
`options(dl=…)`. Отказ соседа приходит от транспорта как `RemoteError`.
Аргумент, который не проходит сигнатуру соседа, — ошибка вызывающего кода:
`ValueError`, а не отказ провода.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping, TypeVar, cast

from awgbot.proto.codec import MethodCodec
from awgbot.proto.ops import OpKind, kind_of, time_ms, wire_ops
from awgbot.proto.errors import PATH_MAX, ApiError, RemoteError, clip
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


def _signature_refusal(e: ApiError, via: str) -> RemoteError:
    """Сосед ответил не по своей же сигнатуре: это его отказ, а не свой."""
    return RemoteError("internal", {"why": "result_signature", "cause": clip(e.data.get("why", "")),
                                    "path": clip(e.data.get("path", ""), PATH_MAX)}, via=via)


def _stub(name: str, fn: Callable[..., Any], module: str, caller: Caller,
          actor: Callable[[], str | None] | None, codec: MethodCodec | None = None) -> Callable[..., Any]:
    codec = codec if codec is not None else MethodCodec(fn, owner=module)
    signature = inspect.signature(fn)
    op = f"{module}.{name}"
    limit = time_ms(fn)

    def call(*args: Any, **kwargs: Any) -> Any:
        bound = signature.bind(None, *args, **kwargs)            # None — на месте self
        values = {k: v for k, v in bound.arguments.items() if k != "self"}
        fds = [values[p] for p in codec.fd_params]
        for index, p in enumerate(codec.fd_params):
            values[p] = index
        opts = _options.get()
        try:
            wire_params = codec.encode_params(values)
        except ApiError as e:                                    # свой код передал соседу негодный аргумент
            raise ValueError(f"{op}: аргумент не по сигнатуре соседа: {e.data}") from None
        wire, got = caller.call(op, wire_params, actor=actor() if actor is not None else None,
                                idem=opts.idem, dl=opts.dl if opts.dl is not None else limit, fds=fds)
        try:
            if not codec.fd_result:
                return codec.decode_result(wire)
            index = codec.decode_result(wire)
        except ApiError as e:                                    # сосед ответил не по своей же сигнатуре
            close_all(got)
            raise _signature_refusal(e, caller.via) from None
        finally:
            if not codec.fd_result:
                close_all(got)                                   # дескрипторов при таком ответе быть не должно
        if index >= len(got):
            close_all(got)
            raise RemoteError("frame", {"why": "result_fd"}, via=caller.via)
        close_all(fd for i, fd in enumerate(got) if i != index)
        return got[index]

    call.__name__ = name
    return call


def remote(api: type[T], module: str, caller: Caller, *,
           actor: Callable[[], str | None] | None = None) -> T:
    """Заглушка `Api` модуля `module` у соседа. `actor` — кто действует (у
    клиентов агента); у клиентов core актора нет."""
    members = {name: staticmethod(_stub(name, fn, module, caller, actor))
               for name, fn in wire_ops(api, module).items()}
    return cast(T, type(f"Remote{api.__name__}", (), members)())


# ── заглушка для цикла событий и пачка ───────────────────────────────────────

@dataclass(frozen=True)
class Call:
    """Вызов операции, собранный по сигнатуре и ещё не отправленный: элемент пачки
    (`call_batch` транспорта). Ответ разбирает `result` — тем же кодеком, что у заглушки."""
    op: str
    params: Mapping[str, Any]
    kind: OpKind
    dl: int                                                      # потолок по классу времени операции, мс
    codec: MethodCodec

    def result(self, wire: Any, via: str) -> Any:
        try:
            return self.codec.decode_result(wire)
        except ApiError as e:
            raise _signature_refusal(e, via) from None


def _builder(name: str, fn: Callable[..., Any], module: str, codec: MethodCodec) -> Callable[..., Call]:
    signature = inspect.signature(fn)
    op = f"{module}.{name}"
    kind, limit = kind_of(fn), time_ms(fn)

    def build(*args: Any, **kwargs: Any) -> Call:
        if codec.fd_params or codec.fd_result:
            raise ValueError(f"{op}: в пачке дескрипторов нет — такую операцию зовут отдельно")
        bound = signature.bind(None, *args, **kwargs)            # None — на месте self
        values = {k: v for k, v in bound.arguments.items() if k != "self"}
        try:
            params = codec.encode_params(values)
        except ApiError as e:                                    # свой код передал соседу негодный аргумент
            raise ValueError(f"{op}: аргумент не по сигнатуре соседа: {e.data}") from None
        return Call(op, params, kind, limit, codec)

    build.__name__ = name
    return build


def _async(api: type, name: str, fn: Callable[..., Any], module: str, caller: Caller,
           actor: Callable[[], str | None] | None) -> Callable[..., Any]:
    codec = MethodCodec(fn, owner=module)
    sync = _stub(name, fn, module, caller, actor, codec)
    signature = inspect.signature(fn)

    async def call(*args: Any, **kwargs: Any) -> Any:
        # контекст (служебное `options`, актор вызывающего) нить получает копией — как у `to_thread`
        return await asyncio.to_thread(sync, *args, **kwargs)

    call.__name__ = name
    call.__qualname__ = f"{api.__name__}.{name}"
    call.__doc__ = fn.__doc__
    # подпись — та же, что у метода договора, без `self`: её видят `inspect` и сторож заглушек
    setattr(call, "__signature__", signature.replace(parameters=list(signature.parameters.values())[1:]))
    setattr(call, "call", _builder(name, fn, module, codec))
    return call


def aremote(api: type[T], module: str, caller: Caller, *,
            actor: Callable[[], str | None] | None = None) -> Any:
    """Асинхронная заглушка `Api` модуля `module` у соседа: методы — корутины с подписью
    метода договора, ответ — типы модуля. Тип — `Any`: «тот же `Api`, но корутины»
    проверка типов не выражает; подпись держат `signature.bind` при вызове и сторож заглушек."""
    members = {name: staticmethod(_async(api, name, fn, module, caller, actor))
               for name, fn in wire_ops(api, module).items()}
    return type(f"AsyncRemote{api.__name__}", (), members)()
