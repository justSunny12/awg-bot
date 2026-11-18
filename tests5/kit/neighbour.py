"""Подставной сосед по протоколу договора: `fake(Api)`, `fake(Hold)`.

Объект отвечает ровно на методы протокола: имени нет в протоколе — `AttributeError`; вызов не по
подписи (лишний, недостающий аргумент) — `AssertionError`; у операции договора (`@read`/`@act`)
аргументы и ответ теста проходят ещё и кодек провода — значение, которое сосед по договору не
передал бы, тест не подсунет. Исход, которого тест не задал, — `Unprogrammed`.

    peers = fake(peers_api.Api)
    peers.answer("alive", True)                        # ответ
    peers.answer_with("count", lambda iface: 3)        # ответ функцией аргументов
    peers.refuse("define", "failed", {"why": "busy"})  # отказ ApiError
    …
    assert peers.calls_of("define") == [{"iface": "awg0", …}]

Исходы одной операции берутся по порядку, последний остаётся на следующие вызовы.
"""
from __future__ import annotations

import functools
import inspect
from typing import Any, Callable, Mapping

from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import kind_of

from .script import Call, Outcome, Script, Unprogrammed


def methods_of(proto: type) -> dict[str, Callable[..., Any]]:
    """Публичные методы протокола (с методами его предков-протоколов)."""
    found: dict[str, Callable[..., Any]] = {}
    for name, fn in inspect.getmembers(proto, inspect.isfunction):
        if not name.startswith("_"):
            found[name] = fn
    if not found:
        raise TypeError(f"{proto.__qualname__}: в протоколе нет методов")
    return found


def is_op(fn: Callable[..., Any]) -> bool:
    """Метод — операция договора (`@read`/`@act`), а не метод порта."""
    try:
        return kind_of(fn) in ("read", "act")
    except AttributeError:
        return False


def bind_args(owner: str, op: str, fn: Callable[..., Any], args: tuple[Any, ...],
              kwargs: Mapping[str, Any]) -> dict[str, Any]:
    """Аргументы вызова по именам с умолчаниями подписи; не по подписи — `AssertionError`."""
    try:
        bound = inspect.signature(fn).bind(None, *args, **kwargs)
    except TypeError as e:
        raise AssertionError(f"{owner}.{op}: вызов не по подписи договора — {e}") from None
    bound.apply_defaults()
    named = dict(bound.arguments)
    named.pop(next(iter(inspect.signature(fn).parameters)), None)       # self
    return named


@functools.lru_cache(maxsize=None)
def _codec(fn: Callable[..., Any], owner: str) -> MethodCodec:
    return MethodCodec(fn, owner=owner)


def check_wire(owner: str, op: str, fn: Callable[..., Any], *, args: Mapping[str, Any] | None = None,
               result: Any = None, check_result: bool = False) -> None:
    """Аргументы или ответ операции договора — через кодек её подписи."""
    codec = _codec(fn, owner)
    try:
        if args is not None:
            codec.encode_params(dict(args))
        if check_result:
            codec.encode_result(result)
    except ApiError as e:
        side = "ответ" if check_result else "аргументы"
        raise AssertionError(f"{owner}.{op}: {side} не по договору — {e.data}") from None


class Fake:
    """Подставной сосед. Создаётся `fake(proto)`."""

    def __init__(self, proto: type, name: str = "") -> None:
        self._proto = proto
        self._name = name or proto.__module__.removeprefix("awgbot.").removesuffix(".api") + "." + proto.__qualname__
        self._methods = methods_of(proto)
        self._script = Script(self._name)

    # ── сценарий ─────────────────────────────────────────────────────────────
    def answer(self, op: str, value: Any = None) -> "Fake":
        """Ответить значением (у операции договора — проверенным кодеком её ответа)."""
        fn = self._method(op)
        if is_op(fn):
            check_wire(self._name, op, fn, result=value, check_result=True)
        self._script.add(op, Outcome(value=value))
        return self

    def answer_with(self, op: str, fn: Callable[..., Any]) -> "Fake":
        """Ответить функцией аргументов вызова (по именам)."""
        self._method(op)
        self._script.add(op, Outcome(fn=fn))
        return self

    def refuse(self, op: str, name: str, data: Mapping[str, object] | None = None) -> "Fake":
        """Отказать `ApiError(name, data)`."""
        self._method(op)
        self._script.add(op, Outcome(error=ApiError(name, data)))
        return self

    def raises(self, op: str, error: BaseException) -> "Fake":
        """Поднять исключение (порт, чей договор называет своё исключение)."""
        self._method(op)
        self._script.add(op, Outcome(error=error))
        return self

    # ── журнал ───────────────────────────────────────────────────────────────
    @property
    def calls(self) -> list[Call]:
        return list(self._script.calls)

    def calls_of(self, op: str) -> list[Mapping[str, Any]]:
        self._method(op)
        return self._script.of(op)

    def ops(self) -> list[str]:
        return self._script.ops()

    # ── вызовы ───────────────────────────────────────────────────────────────
    def _method(self, op: str) -> Callable[..., Any]:
        fn = self._methods.get(op)
        if fn is None:
            raise AttributeError(f"{self._name}: в договоре нет {op!r}")
        return fn

    def __getattr__(self, op: str) -> Callable[..., Any]:
        if op.startswith("_"):
            raise AttributeError(op)
        fn = self._method(op)

        def call(*args: Any, **kwargs: Any) -> Any:
            named = bind_args(self._name, op, fn, args, kwargs)
            if is_op(fn):
                check_wire(self._name, op, fn, args=named)
            return self._script.take(op, named)

        call.__name__ = op
        return call

    def __repr__(self) -> str:
        return f"fake({self._name})"


def fake(proto: type, name: str = "") -> Any:
    """Подставной сосед по протоколу `proto`. Тип ответа — `Any`: строке `build(..., peers=fake(Api))`
    подставной объект годится вместо договора."""
    return Fake(proto, name)


__all__ = ["Fake", "Unprogrammed", "bind_args", "check_wire", "fake", "is_op", "methods_of"]
