"""masks.py — образ аргументов провода для отпечатка повтора: секретные листья — пометкой.

Отпечаток запроса под ключом идемпотентности хранится сутки, а хэш короткой фразы перебирается: значение
секрета (`WgPriv`, пометка `Hidden()`) в него не входит. Пометкой заменяется только сам секретный лист, а не
весь аргумент, в котором он лежит: повтор с другим логином, адресом или портом рядом с паролем — другой
запрос, и отпечаток обязан это видеть. Обход — по типу аргумента, теми же правилами, что у кодека.
"""
from __future__ import annotations

import dataclasses
import types as _types
import typing
from typing import Annotated, Any, Final, Mapping, Union, get_args, get_origin

from awgbot.proto.codec import secret_in
from awgbot.proto.types import SECRETS, Hidden

MARK: Final = "<hidden>"            # на месте секрета в отпечатке всегда она — само значение не важно


def _secret_leaf(tp: Any) -> bool:
    try:
        if tp in SECRETS:
            return True
    except TypeError:                   # нехешируемая аннотация — сама не секрет
        pass
    return get_origin(tp) is Annotated and any(isinstance(m, Hidden) for m in get_args(tp)[1:])


def masked(tp: Any, wire: Any, binding: Mapping[Any, Any] | None = None) -> Any:
    """`wire` — значение типа `tp` в образе провода; секретные листья — `MARK`. Форма значения не та, что
    у типа с секретом внутри, — пометкой всё значение: что в нём секрет, не узнать."""
    bound = dict(binding or {})
    if isinstance(tp, typing.TypeVar):
        return masked(bound[tp], wire, bound) if tp in bound else MARK
    if not secret_in(tp):
        return wire
    if _secret_leaf(tp):
        return MARK
    origin = get_origin(tp)
    if origin is Annotated:
        return masked(get_args(tp)[0], wire, bound)
    if wire is None:
        return None
    if origin in (Union, _types.UnionType):
        rest = [a for a in get_args(tp) if a is not type(None)]
        return masked(rest[0], wire, bound) if len(rest) == 1 else MARK
    if origin in (tuple, list):
        return [masked(get_args(tp)[0], x, bound) for x in wire] if isinstance(wire, list) else MARK
    if origin is dict:
        return {k: masked(get_args(tp)[1], x, bound) for k, x in wire.items()} if isinstance(wire, dict) else MARK
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target) and isinstance(wire, dict):
        inner = {**bound, **dict(zip(getattr(target, "__parameters__", ()), get_args(tp)))}
        hints = typing.get_type_hints(target, include_extras=True)
        return {k: masked(hints[k], x, inner) if k in hints else x for k, x in wire.items()}
    return MARK


def printable(secret: Mapping[str, Any], params: Mapping[str, Any]) -> dict[str, Any]:
    """Аргументы провода для отпечатка: у аргументов из `secret` (имя → тип) секретные листья — `MARK`."""
    return {k: masked(secret[k], v) if k in secret else v for k, v in params.items()}


__all__ = ["MARK", "masked", "printable"]
