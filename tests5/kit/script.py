"""Сценарий ответов подставного объекта: что отвечать на каждую операцию, по порядку.

Общий приём подставного соседа (`neighbour.fake`) и подставной службы хоста (`host.FakeHost`):
тест записывает исходы операции по одному — ответ, ответ функцией, отказ; вызовы берут их по
порядку, последний исход остаётся на все следующие вызовы. Операция без единого исхода —
`Unprogrammed`: провал теста с именем операции (подставной объект ничего не выдумывает).

Исход, добавленный после уже заданных, встаёт в очередь за ними. Сменить ответ посреди теста —
`reset(op)`: заданные исходы операции забыты (журнал вызовов остаётся), дальше — только новые.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping


class Unprogrammed(AssertionError):
    """Вызов операции, исхода которой тест не задал."""


@dataclass(frozen=True)
class Call:
    """Записанный вызов: операция и аргументы по именам (умолчания подписи — подставлены)."""
    op: str
    args: Mapping[str, Any]


@dataclass
class Outcome:
    value: Any = None
    fn: Callable[..., Any] | None = None
    error: BaseException | None = None


@dataclass
class Script:
    """Исходы операций и журнал вызовов."""
    owner: str
    calls: list[Call] = field(default_factory=list)
    _plan: dict[str, list[Outcome]] = field(default_factory=dict)

    def add(self, op: str, outcome: Outcome) -> None:
        self._plan.setdefault(op, []).append(outcome)

    def reset(self, op: str) -> None:
        """Забыть заданные исходы операции; записанные вызовы остаются в журнале."""
        self._plan.pop(op, None)

    def programmed(self, op: str) -> bool:
        return bool(self._plan.get(op))

    def take(self, op: str, args: Mapping[str, Any]) -> Any:
        """Записать вызов и исполнить его исход."""
        self.calls.append(Call(op, dict(args)))
        plan = self._plan.get(op)
        if not plan:
            raise Unprogrammed(f"{self.owner}: вызов {op}({_show(args)}) — исход в тесте не задан")
        outcome = plan.pop(0) if len(plan) > 1 else plan[0]
        if outcome.error is not None:
            raise outcome.error
        if outcome.fn is not None:
            return outcome.fn(**args)
        return outcome.value

    def of(self, op: str) -> list[Mapping[str, Any]]:
        """Аргументы вызовов одной операции по порядку."""
        return [c.args for c in self.calls if c.op == op]

    def ops(self) -> list[str]:
        """Имена вызванных операций по порядку."""
        return [c.op for c in self.calls]


def _show(args: Mapping[str, Any]) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in args.items())


__all__ = ["Call", "Outcome", "Script", "Unprogrammed"]
