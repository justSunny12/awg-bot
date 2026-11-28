"""Подставной сосед по протоколу договора: `fake(Api)`, `fake(Hold)`.

Объект отвечает ровно на методы протокола: имени нет в протоколе — `AttributeError`; вызов не по
подписи (лишний, недостающий аргумент) — `AssertionError`; у операции договора (`@read`/`@act`)
аргументы и ответ теста проходят ещё и кодек провода — значение, которое сосед по договору не
передал бы, тест не подсунет. Исход, которого тест не задал, — `Unprogrammed`. Операция в своём
процессе (`@internal`) с деревом JSON в подписи (`slots.say(body: Mapping[str, Json])`), которое кодек
провода не передаёт, сверяется по частям: дерево JSON — проверкой формы, прочее — кодеком.

    peers = fake(peers_api.Api)
    peers.answer("alive", True)                        # ответ
    peers.answer_with("count", lambda iface: 3)        # ответ функцией аргументов
    peers.refuse("define", "failed", {"why": "busy"})  # отказ ApiError
    …
    assert peers.calls_of("define") == [{"iface": "awg0", …}]

Исходы одной операции берутся по порядку, последний остаётся на следующие вызовы; `reset(op)` —
забыть заданные исходы и задать новые (сменить ответ посреди теста).

Порт из одного `__call__` (достройщик) методов без «_» не имеет — для него
`fake_call(Протокол)`: тот же сценарий без имени операции, вызов сверяется с подписью `__call__`.

    completes = fake_call(identity_needs.Completes)
    completes.answer_with(lambda claimed: None)
    …
    assert completes.calls == [(claimed,)]
"""
from __future__ import annotations

import collections.abc
import dataclasses
import functools
import inspect
import types
import typing
from typing import Any, Callable, Final, Mapping

from awgbot.proto.codec import MethodCodec, SchemaError
from awgbot.proto.codec import encode as wire_encode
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


# ── операции в своём процессе с деревом JSON ────────────────────────────────
# Операция `@internal` (правило без адресатов — только модули агента в своём процессе) по проводу не ходит, и её
# подпись вправе нести тип, которого кодек провода не передаёт: дерево JSON (`wire.gwchan.kinds.Json` —
# рекурсивный союз через `ForwardRef("Json")`, тело слова канала). Такой операции аргументы и ответ сверяются по
# частям: что кодек берёт — кодеком, дерево JSON — проверкой формы (`None`, `bool`, `int`, `str`, списки и словари
# со строковыми ключами), прочее — отказ сборки кодека как есть.

_JSON_REF: Final = "ForwardRef('Json')"


def _in_process(fn: Callable[..., Any]) -> bool:
    from awgbot.agent.access.model import rule_of
    found = rule_of(fn)
    return found is not None and not found.roles and not found.anyone


def _json_tree(tp: Any) -> bool:
    return _JSON_REF in repr(tp)


def _is_json(v: Any) -> bool:
    if v is None or isinstance(v, (bool, int, str)):
        return True
    if isinstance(v, list):
        return all(_is_json(x) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and _is_json(x) for k, x in v.items())
    return False


def _json_ok(tp: Any, v: Any) -> bool:
    """Значение дерева JSON по его аннотации: `Mapping[str, Json]` — словарь из дерева, сам `Json` — дерево."""
    if typing.get_origin(tp) in (collections.abc.Mapping, dict):
        return isinstance(v, Mapping) and _is_json(dict(v))
    return _is_json(v)


def _kind_ok(tp: Any, v: Any) -> bool:
    """Значение — названного вида: запись — экземпляр своего класса, словарь — словарь, набор — кортеж или список;
    `X | None` — любой из членов; прочее не судится."""
    if typing.get_origin(tp) is typing.Annotated:
        return _kind_ok(typing.get_args(tp)[0], v)
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        return any(_kind_ok(member, v) for member in typing.get_args(tp))
    if tp is type(None):
        return v is None
    if origin in (collections.abc.Mapping, dict):
        return isinstance(v, Mapping)
    if origin in (tuple, list, collections.abc.Sequence):
        return isinstance(v, (tuple, list))
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return isinstance(v, tp)
    return True


def _check_parts(owner: str, op: str, fn: Callable[..., Any], args: Mapping[str, Any] | None, result: Any,
                 check_result: bool) -> None:
    hints = typing.get_type_hints(fn, include_extras=True)
    pairs: list[tuple[str, Any, Any]] = []
    if args is not None:
        pairs += [(name, hints[name], value) for name, value in args.items()]
    if check_result:
        pairs.append(("→ ответ", hints["return"], result))
    for name, tp, value in pairs:
        if _json_tree(tp):
            if not _json_ok(tp, value):
                raise AssertionError(f"{owner}.{op}({name}): не дерево JSON — {value!r}")
            continue
        try:
            wire_encode(tp, value)
        except ApiError as e:
            raise AssertionError(f"{owner}.{op}({name}): не по договору — {e.data}") from None
        except SchemaError:
            # тип, который провод не возит вовсе (словарь с ключами-перечнем, запись со словарём внутри: документ
            # шлюза, снимок) — у операции в своём процессе сверяется видом значения
            if not _kind_ok(tp, value):
                raise AssertionError(f"{owner}.{op}({name}): значение не того вида — {type(value).__name__}") from None


def check_wire(owner: str, op: str, fn: Callable[..., Any], *, args: Mapping[str, Any] | None = None,
               result: Any = None, check_result: bool = False) -> None:
    """Аргументы или ответ операции договора — через кодек её подписи (операции в своём процессе с деревом JSON —
    по частям, см. выше)."""
    try:
        codec = _codec(fn, owner)
    except SchemaError:
        if not _in_process(fn):
            raise
        _check_parts(owner, op, fn, args, result, check_result)
        return
    try:
        if args is not None:
            codec.encode_params(dict(args))
        if check_result:
            codec.encode_result(result)
    except ApiError as e:
        side = "ответ" if check_result else "аргументы"
        raise AssertionError(f"{owner}.{op}: {side} не по договору — {e.data}") from None


def _owner(proto: type) -> str:
    """Владелец протокола в имени подставного соседа: договор модуля (`api.py`) и его порты (`needs.py`) называются
    одинаково — `agent.slots.Traffic`, а не по файлу."""
    return proto.__module__.removeprefix("awgbot.").removesuffix(".api").removesuffix(".needs")


class Fake:
    """Подставной сосед. Создаётся `fake(proto)`."""

    def __init__(self, proto: type, name: str = "") -> None:
        self._proto = proto
        self._name = name or _owner(proto) + "." + proto.__qualname__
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

    def reset(self, op: str) -> "Fake":
        """Забыть заданные исходы операции (журнал вызовов остаётся): дальше — только заданное после."""
        self._method(op)
        self._script.reset(op)
        return self

    def programmed(self, op: str) -> bool:
        """Задан ли исход операции: общий стенд ставит ответ по умолчанию, только если тест (или стенд-наследник)
        его ещё не задал — иначе умолчание встало бы в очередь перед ответом теста."""
        self._method(op)
        return self._script.programmed(op)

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


CALL = "__call__"


class CallPort:
    """Подставной вызываемый порт (протокол из одного `__call__`). Создаётся `fake_call(proto)`;
    `CallPort(name)` без протокола подписи не сверяет. Сценарий — как у `Fake`, без имени операции:
    `answer(v)`, `answer_with(fn)` (функция позиционных аргументов вызова), `refuse(name, data)`,
    `raises(e)`, `reset()`; `calls` — аргументы вызовов по порядку."""

    def __init__(self, name: str, proto: type | None = None) -> None:
        self._name = name
        self._fn: Callable[..., Any] | None = None
        if proto is not None:
            fn = proto.__dict__.get(CALL)
            if not inspect.isfunction(fn):
                raise TypeError(f"{proto.__qualname__}: в протоколе нет __call__")
            self._fn = fn
        self._script = Script(name)

    def answer(self, value: Any = None) -> "CallPort":
        self._script.add(CALL, Outcome(value=value))
        return self

    def answer_with(self, fn: Callable[..., Any]) -> "CallPort":
        self._script.add(CALL, Outcome(fn=lambda args: fn(*args)))
        return self

    def refuse(self, name: str, data: Mapping[str, object] | None = None) -> "CallPort":
        self._script.add(CALL, Outcome(error=ApiError(name, data)))
        return self

    def raises(self, error: BaseException) -> "CallPort":
        self._script.add(CALL, Outcome(error=error))
        return self

    def reset(self) -> "CallPort":
        """Забыть заданные исходы (журнал вызовов остаётся): дальше — только то, что задано после."""
        self._script.reset(CALL)
        return self

    @property
    def calls(self) -> list[tuple[Any, ...]]:
        """Аргументы вызовов по порядку: по подписи протокола (с умолчаниями), без протокола —
        позиционные, за ними именованные."""
        return [c["args"] for c in self._script.of(CALL)]

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self._fn is not None:
            got = tuple(bind_args(self._name, CALL, self._fn, args, kwargs).values())
        else:
            got = args + tuple(kwargs.values())
        return self._script.take(CALL, {"args": got})

    def __repr__(self) -> str:
        return f"fake_call({self._name})"


def fake_call(proto: type, name: str = "") -> Any:
    """Подставной вызываемый порт по протоколу `proto` (одного `__call__`): вызов не по его подписи —
    `AssertionError`, исход, которого тест не задал, — `Unprogrammed`."""
    return CallPort(name or f"{_owner(proto)}.{proto.__qualname__}", proto)


__all__ = ["CallPort", "Fake", "Unprogrammed", "bind_args", "check_wire", "fake", "fake_call", "is_op",
           "methods_of"]
