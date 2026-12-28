"""Журнал подставной службы хоста — общая часть сцен стендов (`gw/*/_make.py`, `net/*/_make.py`).

Сцена отвечает из своего состояния, а порядок вызовов, заданные отказы и вызовы внутри транзакции базы у всех сцен
одни: операция сначала записана, потом отказывает или отвечает.
"""
from __future__ import annotations

from typing import Any, Callable

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import HostRefusal


def refusal(op: str, code: str = "failed", why: str = "exit") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY"))     # type: ignore[arg-type]


class HostLog:
    """Предок сцены: `journal` — (операция, аргументы) по порядку, `fail` — операция → отказ, `under_tx` — вызовы
    внутри транзакции (`in_tx` ставит тест над стендом)."""

    def __init__(self) -> None:
        self.fail: dict[str, HostRefused] = {}
        self.journal: list[tuple[str, dict[str, Any]]] = []
        self.in_tx: Callable[[], bool] | None = None
        self.under_tx: list[str] = []

    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            self._mark(op)
            err = self.fail.get(op)
            if err is not None:
                raise err
            return fn(**args)
        return run

    def _mark(self, op: str) -> None:
        if self.in_tx is not None and self.in_tx():
            self.under_tx.append(op)

    def refuse(self, op: str, code: str = "failed", why: str = "exit") -> None:
        self.fail[op] = refusal(op, code, why)

    def allow(self, op: str) -> None:
        self.fail.pop(op, None)

    def ops(self, prefix: str = "") -> list[str]:
        return [op for op, _ in self.journal if op.startswith(prefix)]

    def calls(self, op: str) -> list[dict[str, Any]]:
        return [a for o, a in self.journal if o == op]


__all__ = ["HostLog", "refusal"]
