"""forms.py — форма слова локального канала: строка байтов ↔ (операция, аргументы) и сверка аргументов с подписью
метода стороны.

Слово — одна строка: кодек данных автоматов (`fsm/codec`) над `{"op": имя, "a": {аргумент: значение}}`. Кодек везёт
датаклассы продукта, кортежи и словари с сохранением типов; байтов он не знает, поэтому байты (реплика гостя) едут
записью `Raw` этого файла и на приёме снова становятся байтами — без hex внутри строк договора и без потерь.

Перечень операций стороны — методы её протокола (`api.HostSide`, `api.GuestSide`), и только они: имя из слова ищется
в этом перечне, а не среди атрибутов исполнителя. Аргументы сверяются с аннотациями подписи метода — тип, перечень,
предел длины и значения, вложенные датаклассы по их полям: слово, которое прошло кодек, но не подпись, не
исполняется.
"""
from __future__ import annotations

import dataclasses
import inspect
import types
import typing
from collections.abc import Mapping as AbcMapping
from collections.abc import Sequence as AbcSequence
from dataclasses import dataclass
from typing import Annotated, Any, Final, Literal, Mapping, Union, get_args, get_origin

from awgbot.agent.reserve.fsm import codec
from awgbot.proto.types import INT_MAX, INT_MIN, SHAPES, Max, Min

_REQUIRED: Final = inspect.Parameter.empty


@dataclass(frozen=True)
class Raw:
    """Байты в слове канала (кодек их не знает): шестнадцатеричной строкой внутри записи."""
    hex: str


class Garbled(ValueError):
    """Строка не слово канала: не кодек, не та форма записи. Текста из строки в отказе нет."""


@dataclass(frozen=True)
class Op:
    """Операция стороны: имена аргументов по порядку, их аннотации и умолчания (`_REQUIRED` — обязателен)."""
    name: str
    hints: Mapping[str, Any]
    defaults: Mapping[str, object]


def ops_of(proto: type) -> Mapping[str, Op]:
    """Перечень операций протокола стороны: его собственные методы (без закрытых и служебных имён)."""
    out: dict[str, Op] = {}
    for name, fn in vars(proto).items():
        if name.startswith("_") or not callable(fn):
            continue
        hints = typing.get_type_hints(fn, include_extras=True)
        params = [p for p in inspect.signature(fn).parameters.values() if p.name != "self"]
        out[name] = Op(name=name, hints={p.name: hints[p.name] for p in params},
                       defaults={p.name: p.default for p in params})
    return out


# ── строка ↔ слово ──────────────────────────────────────────────────────────
def _wrap(value: object) -> object:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return Raw(bytes(value).hex())
    if isinstance(value, (tuple, list)):
        return tuple(_wrap(v) for v in value)
    if isinstance(value, AbcMapping):
        return {k: _wrap(v) for k, v in value.items()}
    return value


def _unwrap(value: object) -> object:
    if isinstance(value, Raw):
        if not isinstance(value.hex, str):
            raise Garbled("raw")
        try:
            return bytes.fromhex(value.hex)
        except ValueError:
            raise Garbled("raw") from None
    if isinstance(value, tuple):
        return tuple(_unwrap(v) for v in value)
    if isinstance(value, dict):
        return {k: _unwrap(v) for k, v in value.items()}
    return value


def pack(op: str, args: Mapping[str, object]) -> bytes:
    """Слово строкой с переводом строки на конце. Значение, которое кодек не везёт, — `codec.CodecError`."""
    return (codec.dump({"op": op, "a": _wrap(dict(args))}) + "\n").encode("utf-8")


def unpack(line: bytes) -> tuple[str, dict[str, object]]:
    """(операция, аргументы) из строки; не слово — `Garbled`."""
    try:
        text = line.decode("utf-8").rstrip("\n")
        got = codec.load(text)
    except (UnicodeDecodeError, codec.CodecError, RecursionError):
        raise Garbled("codec") from None
    if not isinstance(got, dict) or set(got) != {"op", "a"}:
        raise Garbled("shape")
    op, args = got["op"], got["a"]
    if not isinstance(op, str) or not isinstance(args, dict):
        raise Garbled("shape")
    unwrapped = _unwrap(args)
    assert isinstance(unwrapped, dict)
    return op, unwrapped


# ── сверка с подписью ────────────────────────────────────────────────────────
def bind(op: Op, args: Mapping[str, object]) -> dict[str, object] | None:
    """Аргументы для вызова по подписи: лишнего имени нет, обязательные есть, каждое значение — по аннотации;
    недостающие необязательные — умолчанием. Не по форме — `None`."""
    if any(name not in op.hints for name in args):
        return None
    out: dict[str, object] = {}
    for name, tp in op.hints.items():
        if name in args:
            value = args[name]
        elif op.defaults[name] is not _REQUIRED:
            value = op.defaults[name]
        else:
            return None
        if not fits(tp, value):
            return None
        out[name] = value
    return out


def _split(tp: Any) -> tuple[Any, list[object]]:
    marks: list[object] = []
    while get_origin(tp) is Annotated:
        args = get_args(tp)
        tp, marks = args[0], marks + list(args[1:])
    return tp, marks


def _sized(n: int, marks: list[object]) -> bool:
    lo = next((m.n for m in marks if isinstance(m, Min)), None)
    hi = next((m.n for m in marks if isinstance(m, Max)), None)
    return (lo is None or n >= lo) and (hi is None or n <= hi)


def fits(tp: Any, value: object) -> bool:
    """Значение по аннотации: `int` (не `bool`), `bool`, `float`, `str`, `bytes`, `Literal`, псевдонимы провода
    (`proto.types.SHAPES`, прочие `NewType` — по основе), объединения, кортежи и последовательности, словари со
    строковыми ключами, замороженные датаклассы по их полям; пределы — `Max`, `Min`."""
    tp, marks = _split(tp)
    return _fits(tp, marks, value)


def _fits(tp: Any, marks: list[object], value: object) -> bool:
    if tp is Any or tp is object:
        return True
    if tp is None or tp is type(None):
        return value is None
    if get_origin(tp) in (Union, types.UnionType):
        return any(fits(arg, value) for arg in get_args(tp))
    if tp in SHAPES:
        return SHAPES[tp](value)
    base = getattr(tp, "__supertype__", None)
    if base is not None:
        inner, more = _split(base)
        return _fits(inner, marks + more, value)
    if get_origin(tp) is Literal:
        return any(value == c and type(value) is type(c) for c in get_args(tp))
    if tp is bool:
        return isinstance(value, bool)
    if tp is int:
        return (isinstance(value, int) and not isinstance(value, bool) and INT_MIN <= value <= INT_MAX
                and _sized(value, marks))
    if tp is float:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if tp is str:
        return isinstance(value, str) and _sized(len(value), marks)
    if tp is bytes:
        return isinstance(value, bytes) and _sized(len(value), marks)
    origin = get_origin(tp)
    if origin in (tuple, list, AbcSequence):
        return _seq(tp, value, marks)
    if origin in (dict, AbcMapping):
        key_tp, val_tp = get_args(tp)
        return (isinstance(value, dict) and _sized(len(value), marks)
                and all(isinstance(k, str) and fits(key_tp, k) and fits(val_tp, v) for k, v in value.items()))
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return _record(tp, value)
    return False


def _seq(tp: Any, value: object, marks: list[object]) -> bool:
    if not isinstance(value, tuple) or not _sized(len(value), marks):
        return False
    args = get_args(tp)
    if get_origin(tp) is tuple and args and args[-1] is not Ellipsis:
        return len(args) == len(value) and all(fits(a, v) for a, v in zip(args, value))
    item = args[0] if args else Any
    return all(fits(item, v) for v in value)


def _record(cls: type, value: object) -> bool:
    if type(value) is not cls:
        return False
    hints = typing.get_type_hints(cls, include_extras=True)
    return all(fits(hints[f.name], getattr(value, f.name)) for f in dataclasses.fields(typing.cast(Any, cls)))


__all__ = ["Garbled", "Op", "Raw", "bind", "fits", "ops_of", "pack", "unpack"]
