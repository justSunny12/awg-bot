"""gwserver.py — сборка модулей агента на шлюзе.

У шлюза нет ни профилей, ни устройств, ни подписок: его агент — идентичность
(администратор сервера — участник с ролью и привязками, его называет сопряжение),
права и модули самого шлюза (канал и документ, обвязка локальной сети, монитор,
свои списки). Модули шлюза добавляются сюда по мере переноса; порт не назван —
модуля в сборке нет.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.access.ops import Access
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel


class _NoOwners:
    """Владение для модуля прав: на шлюзе профилей и устройств нет."""

    def profile_of(self, participant: int) -> tuple[ProfileId | None, ProfileId | None, str]:
        return None, None, ""

    def held(self, holder: ProfileId) -> list[DeviceId]:
        return []

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        return None, None


class GwAgent:
    """Модули агента одной установки шлюза."""

    def __init__(self, kernel: Kernel, *, clock: Clock, actor: Callable[[], str | None] = call_actor) -> None:
        """`actor` — актор текущего вызова у всех модулей."""
        self.kernel: Final = kernel
        self.clock: Final = clock
        self.identity: Final = Identity(kernel, clock=clock, actor=actor, completes={},
                                        profiled=lambda participant: False)
        self.access: Final = Access(identity=self.identity, owners=_NoOwners(), actor=actor, snapshot=kernel.snapshot)
