"""Образец значения любого допустимого типа провода — для кругового прохода через кодек."""
from __future__ import annotations

import dataclasses
import enum
import itertools
import types as _types
import typing
from typing import Annotated, Any, Iterable, Literal, Union, get_args, get_origin


# ── образцы типов провода ───────────────────────────────────────────────────

# годные значения псевдонимов словаря proto.types: форму проверяет кодек
def _shaped_samples() -> dict[object, object]:
    from awgbot.proto import types as t
    return {
        t.Moment: "2026-11-05T14:05:00+03:00",
        t.Bytes: 1536,
        t.Seconds: 90,
        t.Addr4: "10.8.0.2",
        t.Net4: "10.8.0.0/24",
        t.IfAddr4: "10.8.0.1/24",
        t.Port: 51820,
        t.WgKey: "A" * 43 + "=",
        t.WgPriv: "A" * 43 + "=",
        t.IfName: "awg0",
        t.Actor: "cli:root",
        t.Fd: 0,
        t.Fingerprint: "0123456789ab",
        t.UiPrint: "0123456789abcdef" * 2,
    }


class NoSample(TypeError):
    """Для типа не построить образец — значит, кодек его не примет."""


def sample(tp: Any, binding: dict[Any, Any] | None = None) -> Any:
    """Непустое годное значение типа `tp` (предел — по нижней границе)."""
    binding = binding or {}
    if isinstance(tp, typing.TypeVar):
        return sample(binding[tp], binding)
    if tp is bool:
        return True
    if tp is int:
        return 7
    if tp is str:
        return "абв"
    if tp is None or tp is type(None):
        return None
    shaped = _shaped_samples()
    if tp in shaped:
        return shaped[tp]
    origin = get_origin(tp)
    if origin is Annotated:
        from awgbot.proto.types import Max, Min
        base, *meta = get_args(tp)
        lo = next((m.n for m in meta if isinstance(m, Min)), None)
        hi = next((m.n for m in meta if isinstance(m, Max)), None)
        return _sized(base, lo, hi, binding)
    if origin is Literal:
        return get_args(tp)[0]
    if origin in (Union, _types.UnionType):
        rest = [a for a in get_args(tp) if a is not type(None)]
        return sample(rest[0], binding)
    if origin in (tuple, list):
        return _sized(tp, None, None, binding)
    if origin is dict:
        return {"ключ": sample(get_args(tp)[1], binding)}
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return next(iter(tp))
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target):
        inner = dict(binding)
        inner.update(zip(getattr(target, "__parameters__", ()), get_args(tp)))
        hints = typing.get_type_hints(target, include_extras=True)
        return _formed(target, {f.name: sample(hints[f.name], inner) for f in dataclasses.fields(target)}, hints)
    raise NoSample(f"нет образца для {tp!r}")


def _nullable(tp: Any) -> bool:
    return get_origin(tp) in (Union, _types.UnionType) and type(None) in get_args(tp)


def _formed(target: type, values: dict[str, Any], hints: dict[str, Any]) -> Any:
    """Экземпляр dataclass с проверкой формы (`wire_problem`, её зовёт кодек): поля по образцу
    своего типа нарушают инвариант между полями (у `Ran` при `ok` назван и `how`, и `why`) —
    необязательные поля по очереди обнуляются, от меньшего числа к большему, пока форма не сойдётся."""
    value = target(**values)
    check = getattr(value, "wire_problem", None)
    if check is None or check() is None:
        return value
    optional = [name for name in values if _nullable(hints[name])]
    for k in range(1, len(optional) + 1):
        for names in itertools.combinations(optional, k):
            value = target(**{**values, **dict.fromkeys(names)})
            if value.wire_problem() is None:
                return value
    raise NoSample(f"образец {target.__name__} не проходит форму: {check()}")


def _sized(tp: Any, lo: int | None, hi: int | None, binding: dict[Any, Any]) -> Any:
    origin = get_origin(tp)
    if origin in (tuple, list):
        n = lo if lo is not None else (1 if hi is None or hi >= 1 else 0)
        item = sample(get_args(tp)[0], binding)
        return origin(item for _ in range(n))
    if origin is dict:
        n = lo if lo is not None else 1
        item = sample(get_args(tp)[1], binding)
        return {f"k{i}": item for i in range(n)}
    if tp is int:
        return lo if lo is not None else (min(7, hi) if hi is not None else 7)
    if tp is str:
        n = lo if lo is not None else (min(3, hi) if hi is not None else 3)
        return "я" * n
    value = sample(tp, binding)                           # псевдоним с пределом: образец уже по форме
    size = value if isinstance(value, int) else len(value)
    if (lo is not None and size < lo) or (hi is not None and size > hi):
        raise NoSample(f"образец {value!r} вне предела [{lo}, {hi}]")
    return value


# ── что достижимо с провода ─────────────────────────────────────────────────

def wire_dataclasses(roots: Iterable[Any]) -> frozenset[type]:
    """Dataclass, до которых доходит обход типов от `roots` (аннотаций операций провода): `Annotated` — первый
    аргумент, объединения и обобщения — все аргументы (у обобщённого dataclass — и сам класс), dataclass — по полям;
    `Literal`, `TypeVar`, `ForwardRef` и строки внутрь не обходятся."""
    found: set[type] = set()
    todo = list(roots)
    while todo:
        tp = todo.pop()
        # повтор отсекает множество найденных: вне dataclass типы — деревья без циклов (рекурсивный союз — через
        # `ForwardRef`, а он не обходится)
        if isinstance(tp, (typing.TypeVar, typing.ForwardRef, str)):
            continue
        origin = get_origin(tp)
        if origin is Literal:
            continue
        if origin is Annotated:
            todo.append(get_args(tp)[0])
            continue
        todo.extend(get_args(tp))
        target = origin if origin is not None else tp
        if isinstance(target, type) and dataclasses.is_dataclass(target) and target not in found:
            found.add(target)
            todo.extend(typing.get_type_hints(target, include_extras=True).values())
    return frozenset(found)
