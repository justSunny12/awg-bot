"""Подставной агент для бота: договоры модулей сборки над образцами ответов, без базы и службы хоста.

`FakeAgent(role)` — вызывающая сторона клиента агента (`awgbot.bot.agent.Transport`: `call`,
`call_batch`, `hello`). Внутри — тот же диспетчер провода, что у настоящего агента
(`awgbot.proto.dispatch`), и тот же транспорт в процессе (`InProc`): аргументы разбираются по
сигнатуре договора, ответ кодируется тем же кодеком, класс вызывающего — `bot`, актор — только
аккаунт чата (правило класса из `awgbot.agent.serve`), повтор действия под тем же ключом отдаёт
прежний исход и второй раз не исполняется, секрет на один показ при повторе не отдаётся. Модули —
по возможностям сборки (`modules_of`), как у клиента: сервер, гостевой экземпляр, шлюз.

Исполнитель каждой операции — образец ответа (`tests/fakeagent_samples/<модуль>.py`, словарь
`SAMPLES`: имя операции → ответ). Образец — значение типа ответа договора, `ApiError` (отказ агента
с кодом) или функция от аргументов операции по их именам (ответ зависит от аргументов, ответ —
дескриптор). Тест меняет ответ своего агента: `fake.answer("devices.get", …)`,
`fake.refuse("devices.rename", "failed", {"why": "…"})`; `fake.silence()` — агент молчит (клиент
получает `AgentDown`).

Что записывается: `calls` — каждая исполненная операция (чтение и действие) с актором и
аргументами; `acts` — исполненные действия, как журнал действий настоящего агента (актор, ключ
события, исход). Повтор под тем же ключом, который агент не исполнил, в `acts` не попадает.

Права актора на операцию и цель (политика модуля прав) и перечень действий, открытых боту, —
не здесь: подставному агенту открыто всё, отказ по правам задаёт образец (`denied`).
"""
from __future__ import annotations

import base64
import dataclasses
import enum
import functools
import importlib
import inspect
import os
import types as _types
import typing
from dataclasses import dataclass
from typing import Annotated, Any, Callable, Literal, Mapping, Sequence, Union

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, modules_of
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Dispatcher, current_call
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.hello import Greeter, Welcome
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.base import BatchCall, Result
from awgbot.proto.transport.fds import close_all
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Actor, Addr4, Bytes, Fd, IfAddr4, IfName, Min, Moment, Net4, Port, WgKey
from tests.botagent import ROLE_CAPS

CLIENT = "bot"
MOMENT = "2026-01-01T00:00:00+00:00"

# значения псевдонимов провода по умолчанию: адреса — из документационных сетей, ключ — заглушка
_SHAPED: dict[object, Any] = {
    Moment: MOMENT, Bytes: 0, Addr4: "192.0.2.10", Net4: "192.0.2.0/24", IfAddr4: "192.0.2.1/24",
    Port: 51820, WgKey: base64.b64encode(b"\xab" * 32).decode(), IfName: "awg0", Actor: "telegram:4242",
}


# ── наименьшее значение типа провода ─────────────────────────────────────────

def blank(tp: Any) -> Any:
    """Наименьшее значение типа договора, которое проходит его кодек: число — 0 (или нижний предел),
    строка — пустая (или нижний предел знаков), набор — пустой, «T | None» — None, Literal — первое
    значение, dataclass — с наименьшими обязательными полями (поля с умолчанием — как есть)."""
    origin = typing.get_origin(tp)
    if origin is Annotated:
        base, *meta = typing.get_args(tp)
        low = max((m.n for m in meta if isinstance(m, Min)), default=None)
        if low is None:
            return blank(base)
        if base is int:
            return low
        if base is str:
            return "x" * low
        container = typing.get_origin(base)                     # набор с нижним пределом длины
        return container(blank(typing.get_args(base)[0]) for _ in range(low))
    if tp in _SHAPED:
        return _SHAPED[tp]
    if tp is int:
        return 0
    if tp is str:
        return ""
    if tp is bool:
        return False
    if tp is None or tp is type(None):
        return None
    if origin is Literal:
        return typing.get_args(tp)[0]
    if origin in (Union, _types.UnionType):
        return None
    if origin is tuple:
        return ()
    if origin is list:
        return []
    if origin is dict:
        return {}
    if isinstance(tp, type) and issubclass(tp, enum.StrEnum):
        return next(iter(tp))
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target):
        return fill(target)
    supertype = getattr(tp, "__supertype__", None)
    if supertype is not None:
        return blank(supertype)
    raise TypeError(f"тип {tp!r} — не тип провода")


def fill(cls: type, **given: Any) -> Any:
    """Модель договора: названные поля — как даны, прочие обязательные — наименьшими значениями."""
    hints = typing.get_type_hints(cls, include_extras=True)
    names = {f.name for f in dataclasses.fields(cls)}
    unknown = sorted(set(given) - names)
    if unknown:
        raise TypeError(f"{cls.__name__}: нет полей {unknown}")
    values = dict(given)
    for f in dataclasses.fields(cls):
        if f.name in values or f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING:
            continue
        values[f.name] = blank(hints[f.name])
    return cls(**values)


# ── образцы и их сверка с договором ─────────────────────────────────────────

def samples_of(attr: str) -> dict[str, Any]:
    """Образцы модуля по атрибуту клиента (`mail` — модуль `notify.mail`): копия словаря."""
    return dict(importlib.import_module(f"tests.fakeagent_samples.{attr}").SAMPLES)


def _fd_result(fn: Callable[..., Any]) -> bool:
    return typing.get_type_hints(fn).get("return") is Fd


def problems(module: str, api: type, samples: Mapping[str, Any]) -> list[str]:
    """Расхождения образцов модуля с его договором: операции без образца, образцы несуществующих
    операций, ответ не по сигнатуре (тот же кодек ответа, что у диспетчера), функция-образец не
    с именами аргументов операции, отказ вместо ответа по умолчанию, дескриптор не функцией."""
    ops = ops_of(api, module)
    found = [f"{module}.{name}: нет образца" for name in sorted(set(ops) - set(samples))]
    found += [f"{module}.{name}: такой операции в договоре нет" for name in sorted(set(samples) - set(ops))]
    for name in sorted(set(ops) & set(samples)):
        fn, sample = ops[name], samples[name]
        op = f"{module}.{name}"
        if isinstance(sample, ApiError):
            found.append(f"{op}: образец по умолчанию — ответ, а не отказ {sample.name}")
            continue
        if callable(sample):
            want = [p for p in inspect.signature(fn).parameters if p != "self"]
            got = inspect.signature(sample).parameters.values()
            if not any(p.kind is p.VAR_KEYWORD for p in got) and [p.name for p in got] != want:
                found.append(f"{op}: функция-образец берёт {[p.name for p in got]}, а договор — {want}")
            continue
        if _fd_result(fn):
            found.append(f"{op}: ответ — дескриптор: образец — функция, открывающая его")
            continue
        codec = MethodCodec(fn, owner=module)
        try:
            back = codec.decode_result(codec.encode_result(sample))
        except ApiError as e:
            found.append(f"{op}: образец не по сигнатуре ответа — {e.data}")
            continue
        if back != sample:
            found.append(f"{op}: образец меняется на проводе: {sample!r} → {back!r}")
    return found


# ── записи ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Seen:
    """Исполненная операция: имя, актор, аргументы в типах договора."""
    op: str
    actor: str | None
    args: Mapping[str, Any]


@dataclass(frozen=True)
class Done:
    """Исполненное действие — как строка журнала действий: актор, ключ события, исход (`ok` или код)."""
    op: str
    actor: str | None
    idem: str | None
    args: Mapping[str, Any]
    outcome: str


# ── подставной агент ─────────────────────────────────────────────────────────

def _method(fake: "FakeAgent", op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Исполнитель операции: подпись и типы — договора (диспетчер сверяет их при сборке), ответ — образец."""
    fd_params = [name for name, tp in typing.get_type_hints(fn).items() if tp is Fd and name != "return"]
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def run(self: Any, **kwargs: Any) -> Any:
        try:
            bound = signature.bind(None, **kwargs)                   # None — на месте self
            bound.apply_defaults()                                   # аргументы с умолчанием — как их видит тело
            args = {k: v for k, v in bound.arguments.items() if k != "self"}
            fake.calls.append(Seen(op, current_call().actor, args))
            sample = fake.samples[op]
            if isinstance(sample, ApiError):
                raise ApiError(sample.name, dict(sample.data))
            return sample(**args) if callable(sample) else sample
        finally:
            close_all(kwargs[name] for name in fd_params)            # дескрипторы, переданные операции, — её
    return run


def _impl(fake: "FakeAgent", module: str, api: type) -> object:
    members = {name: _method(fake, f"{module}.{name}", fn) for name, fn in ops_of(api, module).items()}
    return type(f"Fake{api.__module__.split('.')[-2].title()}", (), members)()


class FakeAgent:
    """Подставной агент сборки роли `role` («client», «guest», «gateway») — см. шапку."""

    def __init__(self, role: str = "client", *, caps: Sequence[str] | None = None) -> None:
        self.caps: tuple[str, ...] = tuple(caps if caps is not None else ROLE_CAPS[role])
        self.modules = modules_of(self.caps)
        self.samples: dict[str, Any] = {f"{module}.{op}": value for attr, (module, _api) in self.modules.items()
                                        for op, value in samples_of(attr).items()}
        self.calls: list[Seen] = []
        self.acts: list[Done] = []
        self._down: ApiError | None = None
        self.dispatcher = Dispatcher(classes=frozenset({CLIENT}), primary=frozenset({CLIENT}),
                                     greeter=Greeter(serve.PART, parts={CLIENT: frozenset({CLIENT})}, caps=self.caps),
                                     actor_rules={CLIENT: serve.ACTORS[CLIENT]}, on_act=self._on_act)
        for _attr, (module, api) in self.modules.items():
            self.dispatcher.add(module, api, _impl(self, module, api))
        self._wire = InProc(self.dispatcher, client=CLIENT, part=CLIENT, via=serve.PART)

    # ── ответы ──────────────────────────────────────────────────────────────
    def answer(self, op: str, value: Any) -> None:
        """Ответ операции `op` («модуль.операция»): значение, `ApiError` или функция от аргументов."""
        if op not in self.samples:
            raise KeyError(f"у сборки {self.caps} нет операции {op}")
        self.samples[op] = value

    def refuse(self, op: str, name: str, data: Mapping[str, Any] | None = None) -> None:
        """Агент отказывает операции `op` кодом `name` с кодовыми словами `data`."""
        self.answer(op, ApiError(name, dict(data or {})))

    def silence(self, why: str = "connect") -> None:
        """Агент молчит: каждый вызов — отказ транспорта (соединения нет)."""
        self._down = RemoteError("unavailable", {"why": why}, via=serve.PART)

    def client(self) -> AgentClient:
        """Клиент агента над этим подставным агентом — с приветом, как в сборке процесса."""
        return AgentClient.connect(self)

    def _on_act(self, call: Any, kwargs: Mapping[str, Any], outcome: Any) -> None:
        self.acts.append(Done(call.op, call.actor, call.idem, dict(kwargs),
                              "ok" if outcome.error is None else outcome.error[0]))

    # ── транспорт клиента агента ────────────────────────────────────────────
    @property
    def via(self) -> str:
        return self._wire.via

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        if self._down is not None:
            raise self._down
        return self._wire.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                   dl: int | None = None) -> list[Any]:
        if self._down is not None:
            raise self._down
        return self._wire.call_batch(calls, actor=actor, dl=dl)

    def hello(self, *, role: str = "", adapter: str = "") -> Welcome:
        if self._down is not None:
            raise self._down
        return self._wire.hello(role=role, adapter=adapter)


def pipe_with(data: bytes) -> int:
    """Читающий конец канала с `data` — ответ-дескриптор образца."""
    r, w = os.pipe()
    try:
        os.write(w, data)
    finally:
        os.close(w)
    return r


__all__ = ["Done", "FakeAgent", "MOMENT", "Seen", "blank", "fill", "pipe_with", "problems", "samples_of"]
