"""_host — сторона хоста модуля slots: линки слотов (`link.slot_*`), таблица адресов в туннеле
(`route.lanmap_*`), занятость установки (`update.state`).

Одна на все роли. Отказ операции — `kernel.host.HostRefused` как есть; исход исполнителя — `core.model.Ran`
как есть: что делать с `end ≠ ok`, решает часть модуля (общая форма — `ran_refused` ниже). Вывод скрипта агент не
разбирает. Факты интерфейсов линков (рукопожатие, адрес пира, счётчики, открытое конфигов, I1 интерфейса сервера) —
операциями `peers`, не здесь. Исполнение — `core.Core` над клиентом службы хоста; тестам — по этому протоколу.
"""
from __future__ import annotations

from typing import Protocol, Sequence, TypeVar

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.iface.model import ConfStage
from awgbot.core.link.model import (I1, Conf, JoinId, SlotJoinHow, SlotJoinStep, SlotLink, SlotPutHow, SlotPutStep,
                                    SlotRekeyHow, SlotRekeyStep, SlotResetHow, SlotRollbackHow)
from awgbot.core.model import Ran
from awgbot.core.route.model import LanEntry, LanPrefix
from awgbot.proto.errors import HostCode, HostRefusal
from awgbot.proto.types import Net4

H = TypeVar("H")


class Host(Protocol):
    # ── линк слота ───────────────────────────────────────────────────────────
    def slot_put(self, link: SlotLink, step: SlotPutStep) -> Ran[SlotPutHow]: ...

    def slot_join(self, link: SlotLink, step: SlotJoinStep, join: JoinId | None = None,
                  replace: bool = False) -> Ran[SlotJoinHow]: ...

    def slot_rekey(self, link: SlotLink, step: SlotRekeyStep, i1: I1 | None = None) -> Ran[SlotRekeyHow]: ...

    def slot_reset(self, link: SlotLink) -> Ran[SlotResetHow]: ...

    def slot_rollback(self, link: SlotLink) -> Ran[SlotRollbackHow]: ...

    def slot_side(self, iface: str, stage: ConfStage = "live") -> Conf:
        """Шлюзовая сторона линка (секрет: из неё выводится ключ канала)."""
        ...

    def link_pub(self, iface: str) -> str:
        """Открытый ключ стороны сервера линка — из его конфига (`iface.params`, закрытый наружу не выходит)."""
        ...

    def slot_ping(self, iface: str) -> int | None:
        """Медиана трёх, мс; не ответил — `None`."""
        ...

    # ── адреса в туннеле ─────────────────────────────────────────────────────
    def lanmap_put(self, entries: Sequence[LanEntry], space: Net4, prefixes: Sequence[LanPrefix]) -> bool: ...

    def lanmap_present(self) -> bool: ...

    # ── занятость установки ──────────────────────────────────────────────────
    def installing(self) -> bool:
        """Идёт установка, фиксация, откат или восстановление (`update.state().busy`). Не узнать — отказ
        (`HostRefused`), а не «свободна»."""
        ...


def ran_refused(op: str, ran: Ran[H]) -> HostRefused:
    """Исход исполнителя с `end ≠ ok` — отказ общей формы: `failed` (отказ скрипта) либо `timeout`, код причины
    службы хоста, хвост вывода — текстом системы."""
    code: HostCode = "timeout" if ran.end == "timeout" else "failed"
    return HostRefused(HostRefusal(op=op, code=code, why=str(ran.why or ""), detail=ran.text))


__all__ = ["Host", "ran_refused"]
