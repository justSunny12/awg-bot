"""codec.py — тела каркаса автоматов в базе: `Row.data`, действие очереди и его исход — JSON с метками типов.

Значение — дерево из `None`, `bool`, `int`, `float`, `str`, кортежей, словарей со строковыми ключами и замороженных
датаклассов продукта. Датакласс едет записью `{"$c": "<модуль>:<имя>", "f": {поле: значение}}`, кортеж — `{"$t": […]}`,
словарь — `{"$d": {…}}`: чтение возвращает ровно то, что писалось (кортеж остаётся кортежем — строка автомата и
действие сравниваются равенством). Чтение строгое: незнакомая метка, класс вне продукта, не датакласс, незнакомое
или недостающее поле — `CodecError` (строка, записанная другим выпуском, не читается «как получится»).
"""
from __future__ import annotations

import dataclasses
import importlib
import json
from typing import Mapping

ROOTS: tuple[str, ...] = ("awgbot.",)   # датаклассы — только из пакетов продукта (тесты каркаса дописывают свой)


class CodecError(ValueError):
    """Значение не переводится: не тот тип при записи либо не та форма при чтении."""


def _tag(cls: type) -> str:
    if not cls.__module__.startswith(ROOTS) or "<locals>" in cls.__qualname__:
        raise CodecError(f"class {cls.__module__}:{cls.__qualname__}")
    return f"{cls.__module__}:{cls.__qualname__}"


def _out(value: object) -> object:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (tuple, list)):
        return {"$t": [_out(v) for v in value]}
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise CodecError("key")
        return {"$d": {str(k): _out(v) for k, v in value.items()}}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {"$c": _tag(type(value)),
                "f": {f.name: _out(getattr(value, f.name)) for f in dataclasses.fields(value)}}
    raise CodecError(f"type {type(value).__name__}")


def _cls(tag: str) -> type:
    module, _, name = tag.partition(":")
    if not module.startswith(ROOTS) or not name:
        raise CodecError(f"tag {tag[:80]}")
    try:
        got: object = importlib.import_module(module)
        for part in name.split("."):
            got = getattr(got, part)
    except (ImportError, AttributeError) as e:
        raise CodecError(f"tag {tag[:80]}") from e
    if not isinstance(got, type) or not dataclasses.is_dataclass(got):
        raise CodecError(f"tag {tag[:80]}")
    return got


def _in(raw: object) -> object:
    if raw is None or isinstance(raw, (bool, int, float, str)):
        return raw
    if not isinstance(raw, dict) or len(raw) == 0:
        raise CodecError("shape")
    if set(raw) == {"$t"} and isinstance(raw["$t"], list):
        return tuple(_in(v) for v in raw["$t"])
    if set(raw) == {"$d"} and isinstance(raw["$d"], dict):
        return {str(k): _in(v) for k, v in raw["$d"].items()}
    if set(raw) == {"$c", "f"} and isinstance(raw["$c"], str) and isinstance(raw["f"], dict):
        cls = _cls(raw["$c"])
        names = {f.name for f in dataclasses.fields(cls)}
        if set(raw["f"]) - names:
            raise CodecError(f"field {sorted(set(raw['f']) - names)[0]}")
        try:
            made: object = cls(**{k: _in(v) for k, v in raw["f"].items()})
        except TypeError as e:                            # нет обязательного поля
            raise CodecError(f"fields {raw['$c'][:80]}") from e
        return made
    raise CodecError("shape")


def dump(value: object) -> str:
    return json.dumps(_out(value), ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def load(text: str) -> object:
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise CodecError("json") from e
    return _in(raw)


__all__ = ["CodecError", "dump", "load"]
