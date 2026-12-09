"""Сверка ответа службы хоста с типами договора: значение операции, исход исполнения
`Ran[H]` и отказы `ApiError` с причиной из перечней `core/model.py` либо слов провода
(`proto/errors.WIRE_WHY`: разбор кодека, класс клиента, актор, привет).

    ran = caller.call("host.awg_prune")
    assert_ran(ran, "refused", why="awg_old_loaded")
    err = caller.refused("host.boot")
    assert_refusal(err, "failed", "read")
"""
from __future__ import annotations

import dataclasses
import sys
import typing
from typing import Any, Final, get_args

from awgbot.core import model as core_model
from awgbot.proto import codec
from awgbot.proto.errors import WIRE_WHY, ApiError
from awgbot.proto.types import SYS_TEXT_MAX

from tests5.kit.arch.whylists import doc_named
from tests5.kit.core import contract

# причины отказа операции по имени отказа — перечни договора службы хоста и слова провода того же
# вида (их называет сам провод до исполнителя: разбор кодека, класс клиента, актор, привет)
_HOST: Final[dict[str, frozenset[str]]] = {
    "busy": frozenset(get_args(core_model.BusyWhy)),
    "unavailable": frozenset(get_args(core_model.UnavailableWhy)),
    "failed": frozenset(get_args(core_model.FailedWhy)),
    "invalid": frozenset(get_args(core_model.InvalidWhy)),
    "denied": frozenset(get_args(core_model.DeniedWhy)),
    "limit": frozenset(get_args(core_model.LimitWhy)),
    "timeout": frozenset(get_args(core_model.TimeoutWhy)),
}
REASONS: Final[dict[str, frozenset[str]]] = {k: v | WIRE_WHY.get(k, frozenset()) for k, v in _HOST.items()}
WHY: Final = frozenset(get_args(core_model.Why))
WARN: Final = frozenset(get_args(core_model.Warn))
END: Final = frozenset(get_args(core_model.End))


def problems(value: Any, path: str = "$") -> list[str]:
    """Нарушенные инварианты значения (`wire_problem` у каждого вложенного dataclass)."""
    found: list[str] = []
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        check = getattr(value, "wire_problem", None)
        if callable(check):
            bad = check()
            if bad is not None:
                found.append(f"{path}: {bad}")
        for f in dataclasses.fields(value):
            found += problems(getattr(value, f.name), f"{path}.{f.name}")
    elif isinstance(value, (tuple, list)):
        for i, item in enumerate(value):
            found += problems(item, f"{path}[{i}]")
    elif isinstance(value, dict):
        for k, item in value.items():
            found += problems(item, f"{path}.{k}")
    return found


def check_value(tp: Any, value: Any) -> None:
    """Значение — ровно тип договора: проходит кодек провода (тип, перечни, пределы) и
    инварианты значений. Иначе — провал теста с местом."""
    try:
        codec.encode(tp, value)
    except ApiError as e:
        raise AssertionError(f"ответ не по договору ({tp!r}): {e!r}") from None
    bad = problems(value)
    assert not bad, f"ответ нарушает инварианты договора: {bad}"


def check_answer(op: str, value: Any) -> None:
    """Ответ операции `op` — тип её договора."""
    if contract.returns_fd(op):
        assert isinstance(value, int) and value >= 0, f"{op}: ответ — дескриптор, а пришло {value!r}"
        return
    check_value(typing.get_type_hints(contract.op_fn(op), include_extras=True)["return"], value)


def check_ran(ran: Any) -> None:
    """Исход исполнения по форме договора: инварианты `Ran`, коды из `Why`/`Warn`."""
    assert isinstance(ran, core_model.Ran), f"ждали исход исполнения Ran, пришло {ran!r}"
    assert ran.end in END, ran
    bad = ran.wire_problem()
    assert bad is None, f"исход нарушает инвариант {bad}: {ran!r}"
    assert ran.why is None or ran.why in WHY, f"причина вне перечня Why: {ran.why!r}"
    assert all(w in WARN for w in ran.warns), f"предупреждения вне перечня Warn: {ran.warns!r}"
    assert len(ran.text) <= SYS_TEXT_MAX, f"текст исхода длиннее {SYS_TEXT_MAX}: {len(ran.text)}"


def assert_ran(ran: Any, end: str, *, how: Any = None, why: str | None = None,
               warns: tuple[str, ...] | None = None) -> None:
    """Исход `end` с названными `how`/`why`/`warns` (не названное — не сверяется, кроме
    инвариантов формы)."""
    check_ran(ran)
    assert ran.end == end, f"ждали исход {end}, пришёл {ran!r}"
    if how is not None:
        assert ran.how == how, f"ждали how={how!r}: {ran!r}"
    if why is not None:
        assert why in WHY, f"тест ждёт причину вне перечня договора: {why!r}"
        assert ran.why == why, f"ждали why={why!r}: {ran!r}"
    if warns is not None:
        assert all(w in WARN for w in warns), f"тест ждёт предупреждения вне перечня: {warns!r}"
        assert tuple(ran.warns) == tuple(warns), f"ждали warns={warns!r}: {ran!r}"


def check_refusal(err: ApiError) -> None:
    """Отказ по форме договора: причина — из перечня своего отказа; `detail` — текст
    системы не длиннее предела; у `limit` — `max`; у `stale` причины нет."""
    assert isinstance(err, ApiError), f"ждали отказ ApiError, пришло {err!r}"
    data = err.data
    why = data.get("why")
    if err.name in REASONS:
        assert why in REASONS[err.name], f"причина {why!r} отказа {err.name} вне перечня договора: {err!r}"
    if err.name == "limit":
        assert isinstance(data.get("max"), int), f"у limit нет предела max: {err!r}"
    if err.name == "stale":
        assert "why" not in data, f"у stale причины нет: {err!r}"
    detail = data.get("detail")
    assert detail is None or (isinstance(detail, str) and len(detail) <= SYS_TEXT_MAX), \
        f"detail — текст системы не длиннее {SYS_TEXT_MAX}: {err!r}"


# коды, общие для всех операций (шапка `core/model.py`): операции их не повторяют
COMMON: Final = frozenset(doc_named(core_model.__doc__ or ""))


def unnamed(op: str, err: ApiError) -> str | None:
    """Отказ службы хоста с кодом перечня, которого договор операции не называет формой `вид{why: слово}` —
    ни докстрокой самой операции, ни шапкой её модуля, ни общими кодами шапки `core/model.py`; иначе `None`.
    Слова провода не судятся: их называет провод, а не операция."""
    why = err.data.get("why")
    if not isinstance(why, str) or why not in _HOST.get(err.name, frozenset()) \
            or why in WIRE_WHY.get(err.name, frozenset()) or (err.name, why) in COMMON:
        return None
    fn = contract.op_fn(op)
    said = doc_named(fn.__doc__ or "") | doc_named(sys.modules[fn.__module__].__doc__ or "")
    if (err.name, why) in said:
        return None
    return f"{op}: отказ `{err.name}{{why: {why}}}` договор операции не называет: {err!r}"


def assert_refusal(err: ApiError, name: str, why: str | None = None, **data: Any) -> None:
    """Отказ `name` с причиной `why` и данными `data` (названные поля сверяются точно)."""
    if why is not None:
        assert why in REASONS.get(name, frozenset()), f"тест ждёт причину {why!r} вне перечня отказа {name}"
    assert err.name == name, f"ждали отказ {name}{{why: {why}}}, пришёл {err!r}"
    check_refusal(err)
    if why is not None:
        assert err.data.get("why") == why, f"ждали why={why!r}: {err!r}"
    for key, want in data.items():
        assert err.data.get(key) == want, f"ждали {key}={want!r} в данных отказа: {err!r}"


__all__ = ["REASONS", "WHY", "WARN", "END", "problems", "check_value", "check_answer",
           "check_ran", "assert_ran", "check_refusal", "assert_refusal", "COMMON", "unnamed"]
