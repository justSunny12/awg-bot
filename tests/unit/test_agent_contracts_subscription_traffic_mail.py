"""Договоры модулей subscription, traffic и notify.mail: каждая операция переносима
проводом, такты и операции «модуль — модулю» с провода закрыты, пароль ящика не
входит ни в один ответ, дни отсрочки клиент не называет.

Цена ошибки: тип, который кодек не передаст, — отказ на каждом вызове после сборки
модуля; такт, открытый с провода, — сброс месяца или снятие приостановок чужой
рукой; пароль в ответе — он уходит клиенту и в журнал; дни отсрочки аргументом —
пользователь по API назвал бы любые.
"""
from __future__ import annotations

import dataclasses
import importlib
import inspect
import typing

import pytest

from awgbot.agent.access.policy import POLICY
from awgbot.proto.codec import MethodCodec
from awgbot.proto.ops import ops_of

pytestmark = pytest.mark.unit

MODULES = {"subscription": "awgbot.agent.subscription.api", "traffic": "awgbot.agent.traffic.api",
           "notify.mail": "awgbot.agent.notify.mail.api"}
OWN = ("subscription.credit_for", "subscription.pause_admin", "subscription.resume_by_code", "subscription.code_live",
       "subscription.expiry_tick", "subscription.pause_tick", "traffic.period_reset", "traffic.poll",
       "traffic.limits_tick", "traffic.month_reset", "notify.mail.fallback_on", "notify.mail.send",
       "notify.mail.resume_tick")


def _ops() -> dict[str, typing.Callable[..., object]]:
    out: dict[str, typing.Callable[..., object]] = {}
    for module, path in MODULES.items():
        out.update({f"{module}.{name}": fn for name, fn in ops_of(importlib.import_module(path).Api, module).items()})
    return out


def _dataclasses_in(tp: object, seen: set[type]) -> None:
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        if tp in seen:
            return
        seen.add(tp)
        for hint in typing.get_type_hints(tp, include_extras=True).values():
            _dataclasses_in(hint, seen)
        return
    for arg in typing.get_args(tp):
        _dataclasses_in(arg, seen)


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner=name.rsplit(".", 1)[0])


@pytest.mark.parametrize("name", OWN)
def test_the_operations_of_the_agent_itself_are_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name


def test_no_answer_of_the_mail_module_carries_the_password():
    for name, fn in _ops().items():
        if not name.startswith("notify.mail."):
            continue
        seen: set[type] = set()
        _dataclasses_in(typing.get_type_hints(fn, include_extras=True).get("return"), seen)
        for cls in seen:
            assert "password" not in {f.name for f in dataclasses.fields(cls)}, (name, cls.__name__)


def test_the_grace_days_are_not_an_argument():
    params = set(inspect.signature(_ops()["subscription.grace_take"]).parameters) - {"self"}
    assert params == {"profile"}


def test_the_clock_shifts_by_the_period_only_with_the_function_of_the_assembly():
    from datetime import datetime, timedelta

    from awgbot.agent.kernel.clock import STORE_TZ, Clock
    at = datetime(2026, 1, 31, 12, 0, tzinfo=STORE_TZ)
    with pytest.raises(RuntimeError):
        Clock().shift(at, "month")
    clock = Clock(add_period=lambda start, kind, extra: start + timedelta(days=30, seconds=extra))
    assert clock.shift(at, "month", 60) == at + timedelta(days=30, seconds=60)
    assert clock.parse("2026-01-31T12:00:00+03:00") == at
    assert clock.parse("2026-01-31T12:00:00") == at, "момент без пояса читается в поясе хранения"
