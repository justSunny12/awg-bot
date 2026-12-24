"""ops.py — операция договора: вид, класс времени, перечень операций класса `Api`.

Договор модуля (`api.py`) помечает каждый метод `@read` или `@act` — отсюда
диспетчер берёт вид операции и её потолок времени, а заглушка клиента —
потолок вызова по умолчанию. Классы времени — `common/timeouts.CLASS_MS`:
`read`, `apply`, `script` и `wait` (длинное чтение, 30 с). Пометка `@act` называет и то, пишется ли
исход действия в журнал действий (`journal_of`, `journaled`). Правило операции
(кому и через кого она открыта) — пометка `@rule` / `@internal` договора
`access` под пометкой вида: `proto` о правах не знает. Модуль лёгкий: договору нужен только он и типы,
ни транспорта, ни диспетчера за ним не тянется.
"""
from __future__ import annotations

import inspect
import typing
from typing import Any, Callable, Final, Literal, TypeVar, overload

from awgbot.common import timeouts
from awgbot.proto import frame

OpKind = Literal["read", "act"]
F = TypeVar("F", bound=Callable[..., Any])
_KIND_ATTR: Final = "__op_kind__"
_TIME_ATTR: Final = "__op_time__"
_SECRET_ATTR: Final = "__op_secret__"
_LOCAL_ATTR: Final = "__op_local__"
_QUIET_ATTR: Final = "__op_quiet__"
_T = TypeVar("_T")


def _mark(kind: str, default_time: str, fn: F | None, time_class: str | None, secret: bool = False,
          journal: bool = True) -> Any:
    chosen = default_time if time_class is None else time_class
    if chosen not in timeouts.CLASS_MS:
        raise TypeError(f"класс времени {chosen!r} — один из {', '.join(timeouts.CLASS_MS)}")

    def mark(target: F) -> F:
        setattr(target, _KIND_ATTR, kind)
        setattr(target, _TIME_ATTR, chosen)
        if secret:
            setattr(target, _SECRET_ATTR, True)
        if not journal:
            setattr(target, _QUIET_ATTR, True)
        return target
    return mark(fn) if fn is not None else mark


@overload
def read(fn: F) -> F: ...
@overload
def read(*, time: str = ..., secret: bool = ...) -> Callable[[F], F]: ...
def read(fn: F | None = None, *, time: str | None = None, secret: bool = False) -> Any:      # noqa: E302
    """Операция-чтение: состояния не меняет. `@read`, `@read(time="apply")` или
    `@read(time="wait")` — длинное чтение: исполнитель вправе ждать повода до потолка класса
    «ожидание» (`common/timeouts.CLASS_MS["wait"]` — 30 с), поток занят до ответа.
    `secret=True` — ответ несёт секрет (ящик с паролем, команда подключения с токеном): в журнал
    и в данные отказа он не идёт; на провод такая операция отдаётся только при правиле,
    которое это разрешает (у `@internal` — никому)."""
    return _mark("read", "read", fn, time, secret)


@overload
def act(fn: F) -> F: ...
@overload
def act(*, time: str = ..., secret: bool = ..., journal: bool = ...) -> Callable[[F], F]: ...
def act(fn: F | None = None, *, time: str | None = None, secret: bool = False,      # noqa: E302
        journal: bool = True) -> Any:
    """Операция-действие: меняет состояние. `@act` (класс времени — применение)
    или `@act(time="script")`. `secret=True` — ответ несёт секрет, который
    показывается один раз (код, ключ): под ключом идемпотентности он не хранится —
    повтор получает `failed{why: shown_once}`, действие второй раз не исполняется.

    `journal=False` — действие без последствий для данных и для того, что задал человек: замер,
    проверка, проба связи, обновление показа, отметка «на связи» или «написал», служебное
    подтверждение доставки. Журнал действий отвечает, кто что изменил, а не кто куда нажал: исход
    такого действия туда не идёт, кроме отказа в праве (`journaled`). Без пометки действие пишется —
    забытая пометка даёт лишнюю строку, а не пропавшую."""
    return _mark("act", "apply", fn, time, secret, journal)


def secret_of(fn: Callable[..., Any]) -> bool:
    """Ответ операции — секрет: у действия — показываемый один раз, у чтения — не для журнала."""
    return bool(getattr(fn, _SECRET_ATTR, False))


def journal_of(fn: Callable[..., Any]) -> bool:
    """Исход операции пишется в журнал действий: у действия — если оно не помечено `journal=False`; у чтения — нет."""
    return getattr(fn, _KIND_ATTR, None) == "act" and not getattr(fn, _QUIET_ATTR, False)


def journaled(journal: bool, error: str | None) -> bool:
    """Нужна ли строка журнала действий об исходе действия (`error` — код отказа, `None` — успех):
    действие с последствиями пишется всегда; помеченное `journal=False` — только отказом `denied`,
    который сказала сама операция или исполнитель за каналом: чужая попытка — след для разбора, а не
    нажатие. Отказ проверки прав до исполнения в журнал не идёт ни у какого действия."""
    return journal or error == "denied"


def local(fn: _T) -> _T:
    """Операцию зовут только модули своего процесса: на провод она не выходит, и её типы не обязаны его
    проходить. Пометку ставит правило договора без адресатов (`rule()` модуля `access`, в том числе
    `@internal`); диспетчер агента такую операцию не открывает, заглушки соседа
    (`proto/client.py`) такой операции не строят — кодек над её типами не собрался бы."""
    setattr(fn, _LOCAL_ATTR, True)
    return fn


def local_of(fn: Callable[..., Any]) -> bool:
    """Операция помечена `local`: с провода её не зовут."""
    return bool(getattr(fn, _LOCAL_ATTR, False))


def time_ms(fn: Callable[..., Any]) -> int:
    """Потолок времени операции по её классу, мс."""
    return timeouts.CLASS_MS[getattr(fn, _TIME_ATTR, "read")]


def ops_of(api: type, module: str) -> dict[str, Callable[..., Any]]:
    """Операции класса `Api`: публичные функции с видом — все, и провода, и помеченные
    `local`. Перечень провода (заглушки клиента) — `wire_ops`."""
    found: dict[str, Callable[..., Any]] = {}
    for name, fn in inspect.getmembers(api, inspect.isfunction):
        if name.startswith("_"):
            continue
        if getattr(fn, _KIND_ATTR, None) not in ("read", "act"):
            raise TypeError(f"{module}.{name}: у операции нет вида — @read или @act")
        if (inspect.iscoroutinefunction(fn) or inspect.isgeneratorfunction(fn)
                or inspect.isasyncgenfunction(fn)):
            raise TypeError(f"{module}.{name}: операция — обычная функция: исполнитель зовёт её в потоке")
        if not frame.valid_method(f"{module}.{name}"):
            raise TypeError(f"{module}.{name}: такое имя кадр не пропустит")
        found[name] = fn
    if not found:
        raise TypeError(f"{module}: у Api нет операций")
    return found


def wire_ops(api: type, module: str) -> dict[str, Callable[..., Any]]:
    """Операции класса `Api`, которые ходят по проводу: `ops_of` без помеченных `local`."""
    return {name: fn for name, fn in ops_of(api, module).items() if not local_of(fn)}


def kind_of(fn: Callable[..., Any]) -> OpKind:
    """Вид операции, помеченной `@read` или `@act`."""
    kind: OpKind = getattr(fn, _KIND_ATTR)
    return kind


def same_signature(op: str, contract: Callable[..., Any], impl: Callable[..., Any]) -> None:
    """Исполнитель обязан принимать и возвращать ровно то, что обещает договор:
    кодек строится по договору, а зовётся исполнитель."""
    try:
        want, got = inspect.signature(contract), inspect.signature(impl)
        want_types, got_types = typing.get_type_hints(contract), typing.get_type_hints(impl)
    except (TypeError, ValueError, NameError) as e:
        raise TypeError(f"{op}: сигнатура исполнителя не читается: {e}") from None
    if [(p.name, p.kind, p.default) for p in want.parameters.values()] != \
            [(p.name, p.kind, p.default) for p in got.parameters.values()] or want_types != got_types:
        raise TypeError(f"{op}: исполнитель не по договору — {got} вместо {want}")
