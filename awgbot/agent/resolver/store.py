"""store.py — хранилище модуля resolver: решение администратора и отметки молчания резолверов.

Всё лежит ключами состояния `st_resolver` через шов ядра. Решение администратора (`none`, `pending`,
`dismissed`) — ключ-решение: едет в копию и в реплику (вид транзакции ставит шов). Отметки такта
(тревога сказана, прошлый такт резолвер молчал) — счётчики «0» / «1»; то же значение не пишется вовсе.
Одиночная запись вне транзакции вызывающего открывает свою, только если значение меняется: такт,
которому нечего записать, ничего не коммитит.
"""
from __future__ import annotations

from typing import ContextManager, Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.resolver.model import Decision
from awgbot.proto import owners

OWNER: Final = "agent.resolver"
MODULE: Final = "resolver"
DECISION: Final = "private_dns_decision"
ALERTED: Final = "resolver_alerted"              # о молчании резолвера пользователей сказано
FAILED: Final = "resolver_failed_once"           # прошлый такт он молчал, тревоги ещё не было
ADMIN_ALERT: Final = "admin_dns_alert"           # о молчании резолвера администратора сказано (по доставке)
ADMIN_FAILED: Final = "admin_dns_failed_once"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _flag(self, key: str) -> bool:
        return self._state.get(key) == "1"

    def _flag_put(self, key: str, on: bool) -> None:
        self._state.put(key, "1" if on else "0", skip_same=True)

    # ── решение администратора ───────────────────────────────────────────────

    def decision(self) -> Decision:
        """Значение не из перечня (копия чужой версии) за решение не считается."""
        got = self._state.get(DECISION) or ""
        if got == "pending":
            return "pending"
        return "dismissed" if got == "dismissed" else "none"

    def decision_put(self, value: Decision) -> None:
        self._state.put(DECISION, value, skip_same=True)

    # ── отметки такта ────────────────────────────────────────────────────────

    def alerted(self) -> bool:
        return self._flag(ALERTED)

    def alerted_put(self, on: bool) -> None:
        self._flag_put(ALERTED, on)

    def failed(self) -> bool:
        return self._flag(FAILED)

    def failed_put(self, on: bool) -> None:
        self._flag_put(FAILED, on)

    def admin_alert(self) -> bool:
        return self._flag(ADMIN_ALERT)

    def admin_alert_put(self, on: bool) -> None:
        """В транзакции подтверждения доставки: её вид — по её остальным записям."""
        self._flag_put(ADMIN_ALERT, on)

    def admin_failed(self) -> bool:
        return self._flag(ADMIN_FAILED)

    def admin_failed_put(self, on: bool) -> None:
        self._flag_put(ADMIN_FAILED, on)

    def admin_fresh(self) -> None:
        """Резолвер администратора поставлен впервые: счёт молчания с нуля — записью и при том же значении.
        Её коммит будит такты, слушающие модуль: правило «:53 резолвера администратора — только его
        устройствам» встаёт сразу, а не ближайшим тактом сверки файервола."""
        self._state.put(ADMIN_FAILED, "0")


__all__ = ["Store", "table_of"]
