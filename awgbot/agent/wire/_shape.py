"""_shape.py — строгий перевод «тело слова ↔ замороженный датакласс» по его аннотациям: общий словарям канала пары,
гостевого канала, слов кворума, конвертов сопряжения и части VPN пакета.

Форма поля — его аннотация: `int` (не `bool`), `bool`, `str`, `Literal[…]`, псевдонимы провода `proto.types`
(`Addr4`, `WgKey`, … — проверка `SHAPES`), `tuple[T, ...]`, `dict[str, T]`, `T | None`, вложенный датакласс; пределы —
`Annotated[T, Max(n)]`, `Annotated[T, Min(n)]` (длина строки и набора, значение числа). Разбор строгий: лишнее поле,
нет обязательного, не тот тип, длиннее предела, значение вне перечня — `Bad(code, field)`; у каждого словаря своё
исключение с тем же кодом. Поле со значением `None` на провод не кладётся. Имя поля на проводе может отличаться от
имени в датаклассе: `from`, `in` — слова языка (`WIRE`), `t` занято конвертом (вид слова); свои замены (`self` в
`st`) вызывающий добавляет аргументом `names`.
"""
from __future__ import annotations

import dataclasses
import types
import typing
from typing import Annotated, Any, Final, Literal, Mapping, TypeVar, Union, get_args, get_origin

from awgbot.proto.types import INT_MAX, INT_MIN, SHAPES, Max, Min

T = TypeVar("T")
# поля конверта GL1 (`wire/envelope.py`): их кладёт и снимает конверт, словари их не знают. `nonce` — нонс сессии
# стороны: сеанс кладёт его в ПЕРВОЕ слово стороны, каким бы оно ни было (`hello`, `pair_hello` у начавшего; `st`,
# `pair_eph`, `pair_refused`, `need_release`, `state`, `addr` у ответившего), и снимает сам
# (`envelope.nonce_from`): каждое следующее слово подписано нонсом получателя. В прочих словах поле пропускается
ENVELOPE: Final = frozenset({"t", "seq", "ts", "nonce"})
# имя поля в типе → имя на проводе: одно правило всем словарям (`QView.t` — чей ответчик — едет полем `target`)
WIRE: Final = {"frm": "from", "inn": "in", "t": "target"}


class Bad(Exception):
    """Значение не по форме: `code` — missing / extra / type / long / value, `field` — где (путь через точку)."""

    def __init__(self, code: str, field: str = "") -> None:
        super().__init__(code, field)
        self.code = code
        self.field = field


_HINTS: dict[type, dict[str, Any]] = {}


def _hints(cls: type) -> dict[str, Any]:
    got = _HINTS.get(cls)
    if got is None:
        got = _HINTS[cls] = typing.get_type_hints(cls, include_extras=True)
    return got


def fields_of(cls: type) -> tuple[str, ...]:
    """Имена полей датакласса по порядку (без `ClassVar`)."""
    return tuple(f.name for f in dataclasses.fields(cls))


def _split(tp: Any) -> tuple[Any, list[object]]:
    """Тип без `Annotated` и его пометы."""
    marks: list[object] = []
    while get_origin(tp) is Annotated:
        args = get_args(tp)
        tp, marks = args[0], marks + list(args[1:])
    return tp, marks


def _limits(marks: list[object]) -> tuple[int | None, int | None]:
    lo = next((m.n for m in marks if isinstance(m, Min)), None)
    hi = next((m.n for m in marks if isinstance(m, Max)), None)
    return lo, hi


def _is_union(tp: Any) -> bool:
    return get_origin(tp) in (Union, types.UnionType)


def _optional(tp: Any) -> bool:
    tp, _ = _split(tp)
    return _is_union(tp) and type(None) in get_args(tp)


def value(tp: Any, raw: object, where: str = "", names: Mapping[str, str] | None = None) -> Any:
    """Принятое значение по аннотации `tp`; не по форме — `Bad`."""
    tp, marks = _split(tp)
    lo, hi = _limits(marks)
    if tp is Any or tp is object:
        return raw
    if _is_union(tp):
        args = get_args(tp)
        if raw is None:
            if type(None) in args:
                return None
            raise Bad("type", where)
        last: Bad | None = None
        for arg in args:
            if arg is type(None):
                continue
            try:
                return value(arg, raw, where, names)
            except Bad as e:
                last = e
        raise last or Bad("type", where)
    if tp in SHAPES:
        if not SHAPES[tp](raw):
            raise Bad("type" if not isinstance(raw, (str, int)) or isinstance(raw, bool) else "value", where)
        return raw
    if get_origin(tp) is Literal:
        choices = get_args(tp)
        if not any(raw == c and type(raw) is type(c) for c in choices):
            raise Bad("type" if not isinstance(raw, (str, int)) else "value", where)
        return raw
    if tp is bool:
        if not isinstance(raw, bool):
            raise Bad("type", where)
        return raw
    if tp is int:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise Bad("type", where)
        if (lo is not None and raw < lo) or (hi is not None and raw > hi) or not INT_MIN <= raw <= INT_MAX:
            raise Bad("value", where)                     # целое провода — в пределах 64 бит: дальше оно ляжет в базу
        return raw
    if tp is str:
        if not isinstance(raw, str):
            raise Bad("type", where)
        if hi is not None and len(raw) > hi:
            raise Bad("long", where)
        if lo is not None and len(raw) < lo:
            raise Bad("value", where)
        return raw
    origin = get_origin(tp)
    if origin is tuple:
        if not isinstance(raw, list):
            raise Bad("type", where)
        if hi is not None and len(raw) > hi:
            raise Bad("long", where)
        args = get_args(tp)
        item = args[0]
        return tuple(value(item, x, f"{where}[{i}]", names) for i, x in enumerate(raw))
    if origin is dict:
        if not isinstance(raw, dict):
            raise Bad("type", where)
        if hi is not None and len(raw) > hi:
            raise Bad("long", where)
        key_tp, val_tp = get_args(tp)
        out: dict[Any, Any] = {}
        for k, v in raw.items():
            out[value(key_tp, k, where, names)] = value(val_tp, v, f"{where}.{k}", names)
        return out
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return build(tp, raw, where, names)
    raise Bad("type", where)


def prune(tp: Any, raw: object, names: Mapping[str, str] | None = None) -> object:
    """Принятое тело без ключей, которых запись не знает (в глубину: вложенные записи, перечни, словари). Для
    каналов, где незнакомое поле пропускается молча (словарь канала шлюза): более новый выпуск той же линии
    может прислать поле, которого этот выпуск не знает, — слово от этого не теряется. Форма известных полей
    не проверяется — её проверит `build`."""
    tp, _ = _split(tp)
    if _is_union(tp):
        for arg in get_args(tp):
            if arg is not type(None):
                got = prune(arg, raw, names)
                if got is not raw:
                    return got
        return raw
    origin = get_origin(tp)
    if origin is tuple and isinstance(raw, list):
        item = get_args(tp)[0]
        return [prune(item, x, names) for x in raw]
    if origin is dict and isinstance(raw, dict):
        val_tp = get_args(tp)[1]
        return {k: prune(val_tp, v, names) for k, v in raw.items()}
    if isinstance(tp, type) and dataclasses.is_dataclass(tp) and isinstance(raw, dict):
        wire = {**WIRE, **(names or {})}
        hints = _hints(tp)
        known: dict[str, str] = {wire.get(f, f): f for f in fields_of(tp)}
        return {k: prune(hints[known[k]], v, names) for k, v in raw.items() if k in known}
    return raw


def build(cls: type[T], raw: object, where: str = "", names: Mapping[str, str] | None = None,
          skip: frozenset[str] = frozenset()) -> T:
    """Датакласс из словаря: ровно его поля (имена провода — `names`: имя поля → имя на проводе), ключи `skip`
    пропускаются молча (поля конверта)."""
    if not isinstance(raw, dict):
        raise Bad("type", where)
    wire = {**WIRE, **(names or {})}
    hints = _hints(cls)
    known: dict[str, str] = {wire.get(f, f): f for f in fields_of(cls)}
    for key in raw:
        if key not in known and key not in skip:
            raise Bad("extra", f"{where}.{key}" if where else str(key))
    args: dict[str, Any] = {}
    for f in dataclasses.fields(typing.cast(Any, cls)):
        name = wire.get(f.name, f.name)
        path = f"{where}.{name}" if where else name
        if name not in raw:
            if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                if not _optional(hints[f.name]):
                    raise Bad("missing", path)
                args[f.name] = None           # поле `None` на провод не кладётся: без него — «нет»
            continue
        args[f.name] = value(hints[f.name], raw[name], path, names)
    try:
        return cls(**args)
    except (TypeError, ValueError) as e:
        raise Bad("value", where) from e


def dump(obj: object, names: Mapping[str, str] | None = None) -> Any:
    """Значение на провод: датакласс — объектом без полей `None`, набор — списком."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        wire = {**WIRE, **(names or {})}
        out: dict[str, Any] = {}
        for f in dataclasses.fields(obj):
            v = getattr(obj, f.name)
            if v is None:
                continue
            out[wire.get(f.name, f.name)] = dump(v, names)
        return out
    if isinstance(obj, (tuple, list)):
        return [dump(x, names) for x in obj]
    if isinstance(obj, dict):
        return {str(k): dump(v, names) for k, v in obj.items()}
    return obj


def word(kinds: Mapping[str, type], senders: Mapping[str, str], kind: str, body: Mapping[str, object], sender: str,
         names: Mapping[str, str] | None = None) -> object:
    """Принятое слово канала типом: вид из словаря (`unknown`), шлёт его эта сторона (`side`), тело — строго (поля
    конверта пропускаются)."""
    cls = kinds.get(kind)
    if cls is None:
        raise Bad("unknown")
    if senders.get(kind) not in (sender, "both"):
        raise Bad("side")
    return build(cls, dict(body), "", names, skip=ENVELOPE)


def short(v: object, limit: int) -> bool:
    """Непустая строка не длиннее `limit`."""
    return isinstance(v, str) and 0 < len(v) <= limit


__all__ = ["ENVELOPE", "WIRE", "Bad", "build", "dump", "fields_of", "short", "value", "word"]
