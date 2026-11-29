"""codec.py — провод из сигнатур: кодирование и строгий разбор по аннотациям.

Кодек типа строится один раз (`codec_of`) и умеет две вещи: `enc` — значение
Python в JSON-совместимое, `dec` — обратно. Обе стороны проверяют одно и то
же: тип, форму псевдонима, пределы; лишнее поле, не тот тип, выход за предел —
отказ `invalid` с путём до места. Недопустимый в проводе тип (`float`,
`bytes`, `Any`, незамороженный dataclass …) — `SchemaError` при построении,
то есть на старте и в стороже, а не в бою.

`MethodCodec` — то же для метода `Api`: аргументы по именам и ответ.

Хранимое (`decode(..., stored=True)`: образ на диске, запись состояния) — тот же разбор, кроме одного: лишнее
поле записи пропускается строкой журнала (раз на тип и поле). Образ мог записать код новее (откат между
выпусками) или старше (поле с тех пор снято) — по проводу так не бывает, поэтому провод остаётся строгим.
Нового обязательного поля хранимое не терпит: оно вводится только с умолчанием.

Инвариант значения (`types.Checked`): у замороженного dataclass с методом
`wire_problem` кодек зовёт его после сборки значения с провода и перед отправкой;
непустой ответ — `invalid{why: shape}` с путём (на стороне исполнителя ответ не
по сигнатуре диспетчер отдаёт клиенту `internal`). Секрет (`WgPriv`, пометка
`Hidden()`) кодек передаёт как обычное значение — помечает только, в каких аргументах
(`MethodCodec.secret_params`, их типы — `secret_types`) и в ответе (`secret_result`) он есть — хранилищу исходов и журналу.
"""
from __future__ import annotations

import dataclasses
import enum
import inspect
import logging
import types as _types
import typing
from typing import Annotated, Any, Callable, Final, Literal, Union, get_args, get_origin

from awgbot.proto.errors import ApiError, clip, invalid
from awgbot.proto.types import INT_MAX, INT_MIN, SECRETS, SHAPES, STR_MAX, Fd, Hidden, Max, Min

Enc = Callable[[Any, str], Any]
Dec = Callable[[Any, str], Any]


class SchemaError(TypeError):
    """Тип нельзя передать по проводу — ошибка описания, а не данных."""


@dataclasses.dataclass(frozen=True)
class Codec:
    enc: Enc
    dec: Dec


_NONE: Final = type(None)
_MISSING: Final = dataclasses.MISSING
log = logging.getLogger("awgbot.proto")
_TOLD: set[tuple[str, str]] = set()                    # (тип, поле) хранимого, о которых журнал уже сказал


def _skipped(cls: type, key: object) -> None:
    # полное имя: одноимённые записи разных модулей — разные хранимые типы, журнал не должен их сливать
    mark = (f"{cls.__module__}.{cls.__qualname__}", clip(str(key)))
    if mark not in _TOLD:
        _TOLD.add(mark)
        log.warning("хранимое %s: поле %s этому коду не известно — пропускаю", *mark)


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v: object) -> bool:
    """Строка, которая ляжет в провод: одиночный суррогат в UTF-8 не кодируется."""
    if type(v) is not str:
        return False
    if v.isascii():
        return True
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _short(v: str) -> bool:
    """Строка не длиннее предела по умолчанию — в байтах провода, не в знаках."""
    return len(v) <= STR_MAX // 4 or len(v.encode("utf-8")) <= STR_MAX


def _string(capped: bool) -> Codec:
    """Строка. Без своего предела в договоре (`capped`) она не длиннее `STR_MAX`
    байт: большое едет дескриптором, а исключение автор называет пределом в
    сигнатуре — оно видно в договоре, а не случается само."""
    def conv(v: Any, path: str) -> Any:
        if not _text(v):
            raise invalid(path, "type", "str")
        if capped and not _short(v):
            raise ApiError("invalid", {**invalid(path, "above_max").data, "max": STR_MAX})
        return v
    return Codec(conv, conv)


def _scalar(kind: type, name: str) -> Codec:
    if kind is int:
        def ok(v: object) -> bool:
            return _is_int(v) and INT_MIN <= v <= INT_MAX        # type: ignore[operator]
    else:
        def ok(v: object) -> bool:
            return type(v) is kind

    def conv(v: Any, path: str) -> Any:
        if not ok(v):
            raise invalid(path, "type", name)
        return v
    return Codec(conv, conv)


def _none() -> Codec:
    def conv(v: Any, path: str) -> Any:
        if v is not None:
            raise invalid(path, "type", "null")
        return None
    return Codec(conv, conv)


def _literal(values: tuple[Any, ...]) -> Codec:
    for item in values:
        if type(item) not in (str, int, bool):
            raise SchemaError(f"Literal: значение {item!r} — допустимы str, int, bool")

    def conv(v: Any, path: str) -> Any:
        for item in values:
            if type(v) is type(item) and v == item:
                return v
        raise invalid(path, "not_listed")
    return Codec(conv, conv)


def _strenum(cls: type[enum.StrEnum]) -> Codec:
    def enc(v: Any, path: str) -> Any:
        if not isinstance(v, cls):
            raise invalid(path, "type", cls.__name__)
        return v.value

    def dec(v: Any, path: str) -> Any:
        if type(v) is not str:
            raise invalid(path, "type", "str")
        try:
            return cls(v)
        except ValueError:
            raise invalid(path, "not_listed") from None
    return Codec(enc, dec)


def _sequence(item: Codec, python: type) -> Codec:
    def enc(v: Any, path: str) -> Any:
        if type(v) is not python:
            raise invalid(path, "type", python.__name__)
        items = typing.cast("typing.Iterable[Any]", v)
        return [item.enc(x, f"{path}[{i}]") for i, x in enumerate(items)]

    def dec(v: Any, path: str) -> Any:
        if type(v) is not list:
            raise invalid(path, "type", "array")
        return python(item.dec(x, f"{path}[{i}]") for i, x in enumerate(v))
    return Codec(enc, dec)


def _mapping(item: Codec) -> Codec:
    def conv(side: str) -> Enc:
        def run(v: Any, path: str) -> Any:
            if type(v) is not dict:
                raise invalid(path, "type", "object")
            out: dict[str, Any] = {}
            for key, x in v.items():
                if not _text(key) or not _short(key):
                    raise invalid(path, "key")
                out[key] = getattr(item, side)(x, f"{path}.{clip(key)}")
            return out
        return run
    return Codec(conv("enc"), conv("dec"))


def _optional(item: Codec) -> Codec:
    def enc(v: Any, path: str) -> Any:
        return None if v is None else item.enc(v, path)

    def dec(v: Any, path: str) -> Any:
        return None if v is None else item.dec(v, path)
    return Codec(enc, dec)


def _shaped(base: Codec, shape: Callable[[object], bool], name: str) -> Codec:
    def enc(v: Any, path: str) -> Any:
        if not shape(v):
            raise invalid(path, "shape", name)
        return base.enc(v, path)

    def dec(v: Any, path: str) -> Any:
        out = base.dec(v, path)
        if not shape(out):
            raise invalid(path, "shape", name)
        return out
    return Codec(enc, dec)


def _limited(base: Codec, lo: int | None, hi: int | None) -> Codec:
    def check(v: Any, path: str) -> None:
        size = v if _is_int(v) else len(v)
        if lo is not None and size < lo:
            raise ApiError("invalid", {**invalid(path, "below_min").data, "min": lo})
        if hi is not None and size > hi:
            raise ApiError("invalid", {**invalid(path, "above_max").data, "max": hi})

    def enc(v: Any, path: str) -> Any:
        out = base.enc(v, path)
        check(v, path)
        return out

    def dec(v: Any, path: str) -> Any:
        out = base.dec(v, path)
        check(out, path)
        return out
    return Codec(enc, dec)


def _dataclass(cls: type, binding: dict[Any, Any], seen: tuple[Any, ...], stored: bool) -> Codec:
    params = getattr(cls, "__dataclass_params__", None)
    if params is None or not params.frozen:
        raise SchemaError(f"{cls.__name__}: dataclass должен быть замороженным")
    try:
        hints = typing.get_type_hints(cls, include_extras=True)
    except NameError as e:
        raise SchemaError(f"{cls.__name__}: аннотация не разрешается ({e})") from None
    fields: list[tuple[str, Codec, bool, dataclasses.Field[Any]]] = []
    for f in dataclasses.fields(cls):
        if not f.init:
            raise SchemaError(f"{cls.__name__}.{f.name}: поле вне конструктора")
        try:
            item = _build(hints[f.name], binding, seen, stored)
        except SchemaError as e:
            raise SchemaError(f"{cls.__name__}.{f.name}: {e}") from None
        has_default = f.default is not _MISSING or f.default_factory is not _MISSING
        fields.append((f.name, item, has_default, f))
    names = frozenset(name for name, _, _, _ in fields)
    checked = callable(getattr(cls, "wire_problem", None))

    def check(v: Any, path: str) -> None:
        if checked:
            if problem := v.wire_problem():
                if not (problem.isascii() and problem.isidentifier() and problem.islower() and problem[0].isalpha()):
                    problem = cls.__name__                                  # не кодовое слово — имя типа
                raise invalid(path, "shape", problem)

    def enc(v: Any, path: str) -> Any:
        if type(v) is not cls:
            raise invalid(path, "type", cls.__name__)
        check(v, path)
        return {name: item.enc(getattr(v, name), f"{path}.{name}") for name, item, _, _ in fields}

    def dec(v: Any, path: str) -> Any:
        if type(v) is not dict:
            raise invalid(path, "type", "object")
        extra = [key for key in v if key not in names]
        if extra and not stored:
            raise invalid(f"{path}.{clip(extra[0])}", "extra_field")
        for key in extra:
            _skipped(cls, key)
        kwargs: dict[str, Any] = {}
        for name, item, has_default, _ in fields:
            if name in v:
                kwargs[name] = item.dec(v[name], f"{path}.{name}")
            elif not has_default:
                raise invalid(f"{path}.{name}", "missing_field")
        try:
            out = cls(**kwargs)
        except (ValueError, TypeError):                          # проверка в __post_init__ модели
            raise invalid(path, "model", cls.__name__) from None
        check(out, path)
        return out
    return Codec(enc, dec)


def _build(tp: Any, binding: dict[Any, Any], seen: tuple[Any, ...], stored: bool) -> Codec:
    if isinstance(tp, typing.TypeVar):
        if tp not in binding:
            raise SchemaError(f"параметр типа {tp} не задан")
        return _build(binding[tp], binding, seen, stored)
    if tp is int:
        return _scalar(int, "int")
    if tp is str:
        return _string(capped=True)
    if tp is bool:
        return _scalar(bool, "bool")
    if tp is None or tp is _NONE:
        return _none()
    origin = get_origin(tp)
    if origin is Annotated:
        base_tp, *meta = get_args(tp)
        lo: int | None = None
        hi: int | None = None
        for m in meta:                                           # вложенные пределы складываются: действует строжайший
            if isinstance(m, Max):
                hi = m.n if hi is None else min(hi, m.n)
            elif isinstance(m, Min):
                lo = m.n if lo is None else max(lo, m.n)
            elif not isinstance(m, Hidden):                      # секрет на провод идёт как есть (шапка)
                raise SchemaError(f"Annotated: неизвестная пометка {m!r}")
        # строка со своим пределом сверху — решение автора договора: предел по умолчанию к ней не относится
        base = _string(capped=False) if base_tp is str and hi is not None else _build(base_tp, binding, seen, stored)
        if lo is None and hi is None:
            return base
        base_origin = get_origin(base_tp)
        sized = base_tp in (int, str) or base_origin in (tuple, list, dict) or base_tp in SHAPES
        if not sized:
            raise SchemaError("Annotated: предел — только числу, строке и набору")
        return _limited(base, lo, hi)
    supertype = getattr(tp, "__supertype__", None)
    if tp is Fd:
        raise SchemaError("дескриптор — только аргументом метода или ответом целиком")
    if supertype is not None:
        if tp not in SHAPES:
            raise SchemaError(f"псевдоним {getattr(tp, '__name__', tp)} не из словаря proto.types")
        return _shaped(_build(supertype, binding, seen, stored), SHAPES[tp], tp.__name__)
    if origin is Literal:
        return _literal(get_args(tp))
    if origin in (Union, _types.UnionType):
        args = get_args(tp)
        rest = [a for a in args if a is not _NONE]
        if len(args) != 2 or len(rest) != 1:
            raise SchemaError("объединение — только «T | None»")
        return _optional(_build(rest[0], binding, seen, stored))
    if origin is tuple:
        args = get_args(tp)
        if len(args) != 2 or args[1] is not Ellipsis:
            raise SchemaError("кортеж — только однородный «tuple[T, ...]»")
        return _sequence(_build(args[0], binding, seen, stored), tuple)
    if origin is list:
        (arg,) = get_args(tp)
        return _sequence(_build(arg, binding, seen, stored), list)
    if origin is dict:
        key, value = get_args(tp)
        if key is not str:
            raise SchemaError("словарь — только с ключом-строкой")
        return _mapping(_build(value, binding, seen, stored))
    if isinstance(tp, type) and issubclass(tp, enum.StrEnum):
        return _strenum(tp)
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target):
        if tp in seen:
            raise SchemaError(f"{target.__name__}: тип ссылается на себя")
        inner = dict(binding)
        formal = getattr(target, "__parameters__", ())
        actual = get_args(tp)
        if formal and len(actual) != len(formal):
            raise SchemaError(f"{target.__name__}: не заданы параметры типа")
        for var, arg in zip(formal, actual):
            inner[var] = binding.get(arg, arg) if isinstance(arg, typing.TypeVar) else arg
        return _dataclass(target, inner, seen + (tp,), stored)
    raise SchemaError(f"тип {tp!r} по проводу не передаётся")


_CACHE: dict[Any, Codec] = {}


def codec_of(tp: Any, *, stored: bool = False) -> Codec:
    """Кодек типа; строится один раз. `SchemaError` — тип недопустим. `stored` — разбор хранимого."""
    try:
        return _CACHE[(tp, stored)]
    except (KeyError, TypeError):
        pass
    built = _build(tp, {}, (), stored)
    try:
        _CACHE[(tp, stored)] = built
    except TypeError:                                  # нехешируемая аннотация — без кэша
        pass
    return built


def secret_in(tp: Any, seen: tuple[Any, ...] = ()) -> bool:
    """Тип несёт секрет: `WgPriv` или пометку `Hidden()` — сам, элементом набора, полем записи."""
    try:
        if tp in SECRETS:
            return True
    except TypeError:                                  # нехешируемая аннотация — секретом быть не может
        pass
    origin = get_origin(tp)
    if origin is Annotated:
        base_tp, *meta = get_args(tp)
        return any(isinstance(m, Hidden) for m in meta) or secret_in(base_tp, seen)
    if origin in (Union, _types.UnionType, tuple, list, dict):
        return any(secret_in(a, seen) for a in get_args(tp) if a is not Ellipsis)
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target) and tp not in seen:
        try:
            hints = typing.get_type_hints(target, include_extras=True)
        except NameError:
            return False
        return any(secret_in(h, seen + (tp,)) for h in hints.values())
    return False


def encode(tp: Any, value: Any, path: str = "$") -> Any:
    return codec_of(tp).enc(value, path)


def decode(tp: Any, wire: Any, path: str = "$", *, stored: bool = False) -> Any:
    """`stored` — образ с диска, а не провод: лишнее поле записи пропускается (см. шапку)."""
    return codec_of(tp, stored=stored).dec(wire, path)


@dataclasses.dataclass(frozen=True)
class _Param:
    name: str
    codec: Codec
    required: bool


def _fd_index(v: Any, path: str) -> Any:
    if not _is_int(v) or v < 0:
        raise invalid(path, "fd")
    return v


_FD_INDEX: Final = Codec(_fd_index, _fd_index)


class MethodCodec:
    """Аргументы и ответ одного метода `Api` — из его сигнатуры."""

    def __init__(self, fn: Callable[..., Any], *, owner: str = "") -> None:
        label = f"{owner}.{fn.__name__}" if owner else fn.__name__
        try:
            hints = typing.get_type_hints(fn, include_extras=True)
        except NameError as e:
            raise SchemaError(f"{label}: аннотация не разрешается ({e})") from None
        params: list[_Param] = []
        fd_params: list[str] = []
        secret: dict[str, Any] = {}
        for name, p in inspect.signature(fn).parameters.items():
            if name == "self":
                continue
            if p.kind not in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY):
                raise SchemaError(f"{label}({name}): только именуемые аргументы")
            if name not in hints:
                raise SchemaError(f"{label}({name}): нет аннотации")
            if hints[name] is Fd:
                if p.default is not p.empty:
                    raise SchemaError(f"{label}({name}): у дескриптора нет умолчания")
                fd_params.append(name)
                params.append(_Param(name, _FD_INDEX, True))
                continue
            try:
                item = codec_of(hints[name])
            except SchemaError as e:
                raise SchemaError(f"{label}({name}): {e}") from None
            params.append(_Param(name, item, p.default is p.empty))
            if secret_in(hints[name]):
                secret[name] = hints[name]
        if "return" not in hints:
            raise SchemaError(f"{label}: нет аннотации ответа")
        self.fd_result: Final[bool] = hints["return"] is Fd
        try:
            self.result: Final[Codec] = _FD_INDEX if self.fd_result else codec_of(hints["return"])
        except SchemaError as e:
            raise SchemaError(f"{label} → ответ: {e}") from None
        # аргументы-дескрипторы: по проводу — номер среди приложенных, в порядке объявления
        self.fd_params: Final[tuple[str, ...]] = tuple(fd_params)
        # аргументы и ответ с секретом (`WgPriv`, `Hidden()`): в журнал и в хранилище исходов не идут
        self.secret_params: Final[tuple[str, ...]] = tuple(secret)
        self.secret_types: Final[dict[str, Any]] = secret
        self.secret_result: Final[bool] = not self.fd_result and secret_in(hints["return"])
        self.label: Final[str] = label
        self.params: Final[tuple[_Param, ...]] = tuple(params)
        self._names: Final[frozenset[str]] = frozenset(p.name for p in params)

    def decode_params(self, wire: Any) -> dict[str, Any]:
        """Аргументы с провода → именованные значения Python (сторона исполнителя)."""
        return self._params(wire, "dec")

    def encode_params(self, kwargs: Any) -> dict[str, Any]:
        """Именованные значения Python → аргументы провода (сторона клиента)."""
        return self._params(kwargs, "enc")

    def _params(self, source: Any, side: str) -> dict[str, Any]:
        if type(source) is not dict:
            raise invalid("$", "type", "object")
        for key in source:
            if key not in self._names:
                raise invalid(f"$.{clip(key)}", "extra_arg")
        out: dict[str, Any] = {}
        for p in self.params:
            if p.name in source:
                out[p.name] = getattr(p.codec, side)(source[p.name], f"$.{p.name}")
            elif p.required:
                raise invalid(f"$.{p.name}", "missing_arg")
        return out

    def encode_result(self, value: Any) -> Any:
        return self.result.enc(value, "$")

    def decode_result(self, wire: Any) -> Any:
        return self.result.dec(wire, "$")
