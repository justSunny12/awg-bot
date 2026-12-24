"""Договор службы хоста глазами теста: модули и их операции, классы клиентов операции по
реестру владения, вид и класс времени, образцы аргументов по сигнатуре.

Классы клиентов — данные реестра `awgbot/proto/owners.toml` (записи `[op."модуль.операция"]`,
`clients`); операция без записи открыта только основному классу `agent`. Реестр читается
здесь напрямую (`tomllib`): тесту нужны только записи `op`, и сверка классов не должна
зависеть от разбора остальных видов записей.
"""
from __future__ import annotations

import dataclasses
import enum
import importlib
import inspect
import os
import tomllib
import types as _types
import typing
from pathlib import Path
from typing import Annotated, Any, Callable, Final, Literal, Union, get_args, get_origin

from awgbot.proto import ops as proto_ops
from awgbot.proto import types as T

REPO: Final = Path(__file__).resolve().parents[3]
OWNERS: Final = REPO / "awgbot/proto/owners.toml"

# модули службы хоста с договором (`awgbot/core/<модуль>/api.py`); у `os` договора нет
MODULES: Final = ("link", "iface", "files", "fw", "route", "dns", "lan", "unit", "host", "net", "job", "update")
CLASSES: Final = ("agent", "cli")              # классы клиентов службы хоста (бот класса нет)
PRIMARY: Final = frozenset({"agent"})          # кому операция открыта без записи в реестре


def api(module: str) -> type:
    """Класс `Api` договора модуля."""
    found: type = importlib.import_module(f"awgbot.core.{module}.api").Api
    return found


def ops(module: str) -> dict[str, Callable[..., Any]]:
    """Операции модуля по договору: имя → функция договора."""
    return proto_ops.ops_of(api(module), module)


def all_ops(modules: tuple[str, ...] = MODULES) -> list[str]:
    return [f"{m}.{name}" for m in modules for name in sorted(ops(m))]


def op_fn(op: str) -> Callable[..., Any]:
    module, name = op.split(".", 1)
    return ops(module)[name]


def kind(op: str) -> str:
    return proto_ops.kind_of(op_fn(op))


def time_class(op: str) -> str:
    """Класс времени операции, как его объявил договор (`read`, `apply`, `script`, …)."""
    found: str = getattr(op_fn(op), "__op_time__")
    return found


def secret(op: str) -> bool:
    return proto_ops.secret_of(op_fn(op))


# разбор реестра — раз на процесс и на вид файла: сборка тестов зовёт `clients` по разу на операцию и класс (сотни
# разборов на рабочий процесс); правка файла (время, размер) даёт новое чтение
_PARSED: dict[tuple[str, int, int], dict[str, dict[str, Any]]] = {}


def _ops(path: Path) -> dict[str, dict[str, Any]]:
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _PARSED:
        with open(path, "rb") as f:
            data = tomllib.load(f)
        _PARSED[key] = dict(data.get("op", {}))
    return _PARSED[key]


def registry_ops(path: Path = OWNERS) -> dict[str, dict[str, Any]]:
    """Записи `[op.*]` реестра: имя операции → запись (`owner`, `clients`). Ответ — своя копия."""
    return {op: dict(rec) for op, rec in _ops(path).items()}


def clients(op: str, path: Path = OWNERS) -> frozenset[str]:
    """Классы клиентов, которым операция службы хоста открыта."""
    rec = _ops(path).get(op)
    return PRIMARY if rec is None else frozenset(rec["clients"])


def closed_to(op: str) -> list[str]:
    """Классы службы хоста, которым операция закрыта."""
    return [c for c in CLASSES if c not in clients(op)]


# ── образцы аргументов ───────────────────────────────────────────────────────
KEY: Final = __import__("base64").b64encode(b"\xab" * 32).decode()   # заглушка по форме ключа, не ключ
ALIAS_SAMPLES: Final[dict[object, object]] = {
    T.Moment: "2026-11-19T12:00:00+00:00",
    T.Bytes: 0,
    T.Seconds: 0,
    T.Addr4: "192.0.2.1",
    T.Net4: "192.0.2.0/24",
    T.IfAddr4: "192.0.2.1/24",
    T.Port: 40000,
    T.WgKey: KEY,
    T.WgPriv: KEY,
    T.IfName: "awg0",
    T.Actor: "system:core",
}


def _limits(meta: tuple[Any, ...]) -> tuple[int | None, int | None]:
    lo = hi = None
    for m in meta:
        if isinstance(m, T.Min):
            lo = m.n
        elif isinstance(m, T.Max):
            hi = m.n
    return lo, hi


def sample(tp: Any, *, fd: Callable[[], int] | None = None) -> Any:
    """Значение Python, проходящее кодек провода для типа `tp`: наименьшее по форме
    (пустые наборы, первые варианты перечней, `None` у необязательного)."""
    if tp is T.Fd:
        if fd is None:
            raise TypeError("для дескриптора нужен его источник (`fd=`)")
        return fd()
    if tp in ALIAS_SAMPLES:
        return ALIAS_SAMPLES[tp]
    origin = get_origin(tp)
    if origin is Annotated:
        base, *meta = get_args(tp)
        lo, hi = _limits(tuple(meta))
        inner = get_origin(base)
        if base is str:
            return "a" * (lo or 0)
        if base is int:
            return lo if lo is not None else (0 if hi is None or hi >= 0 else hi)
        if inner in (tuple, list):
            item = get_args(base)[0]
            values = [sample(item, fd=fd) for _ in range(lo or 0)]
            return tuple(values) if inner is tuple else values
        return sample(base, fd=fd)
    if origin is Literal:
        return get_args(tp)[0]
    if origin in (Union, _types.UnionType):
        args = get_args(tp)
        if type(None) in args:
            return None
        return sample(args[0], fd=fd)
    if origin in (tuple, list):
        return () if origin is tuple else []
    if origin is dict:
        return {}
    if tp is bool:
        return False
    if tp is int:
        return 0
    if tp is str:
        return ""
    if tp is type(None) or tp is None:
        return None
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return next(iter(tp))
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        hints = typing.get_type_hints(tp, include_extras=True)
        kw = {f.name: sample(hints[f.name], fd=fd) for f in dataclasses.fields(tp)
              if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING}
        return tp(**kw)
    raise TypeError(f"образца для типа {tp!r} нет")


def params(op: str) -> dict[str, Any]:
    """Аннотации аргументов операции (без `self`, по порядку сигнатуры)."""
    fn = op_fn(op)
    hints = typing.get_type_hints(fn, include_extras=True)
    return {n: hints[n] for n in inspect.signature(fn).parameters if n != "self"}


def sample_args(op: str, *, fd: Callable[[], int] | None = None, **given: Any) -> dict[str, Any]:
    """Аргументы операции по образцу; `given` перекрывает названные. Аргументы с умолчанием
    не называются, если их не дали."""
    fn = op_fn(op)
    sig = inspect.signature(fn)
    out: dict[str, Any] = {}
    for name, tp in params(op).items():
        if name in given:
            out[name] = given[name]
        elif sig.parameters[name].default is inspect.Parameter.empty:
            out[name] = sample(tp, fd=fd)
    extra = set(given) - set(out)
    if extra:
        raise TypeError(f"{op}: у операции нет аргументов {sorted(extra)}")
    return out


def fd_params(op: str) -> tuple[str, ...]:
    return tuple(n for n, tp in params(op).items() if tp is T.Fd)


def returns_fd(op: str) -> bool:
    return typing.get_type_hints(op_fn(op), include_extras=True)["return"] is T.Fd


def role_of(op: str) -> str:
    """Роль хоста, у службы хоста которой операция есть, — по перечню `SERVED` договора модуля; у
    обеих ролей — сервер (служба хоста по умолчанию у обвязки — сервера)."""
    module, _, name = op.partition(".")
    return "server" if name in importlib.import_module(f"awgbot.core.{module}.api").SERVED["server"] else "gateway"


def scratch_fd(data: bytes = b"DUMMY\n") -> int:
    """Дескриптор обычного файла с `data`, читаемого с начала (файл уже удалён с диска)."""
    import tempfile
    f = tempfile.TemporaryFile()
    f.write(data)
    f.seek(0)
    fd = os.dup(f.fileno())
    f.close()
    os.lseek(fd, 0, os.SEEK_SET)
    return fd


__all__ = ["MODULES", "CLASSES", "PRIMARY", "api", "ops", "all_ops", "op_fn", "kind",
           "time_class", "secret", "registry_ops", "clients", "closed_to", "KEY", "sample", "params",
           "sample_args", "fd_params", "returns_fd", "role_of", "scratch_fd"]
