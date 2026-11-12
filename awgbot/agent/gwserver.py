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
from awgbot.agent.gw.cfg import ops as cfg_ops
from awgbot.agent.gw.join import ops as join_ops
from awgbot.agent.gw.keep import ops as keep_ops
from awgbot.agent.gw.report import ops as report_ops
from awgbot.agent.gw.upd import ops as upd_ops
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

    def __init__(self, kernel: Kernel, *, clock: Clock, actor: Callable[[], str | None] = call_actor,
                 cfg: cfg_ops.Ports | None = None, join: join_ops.Ports | None = None,
                 keep: keep_ops.Ports | None = None, upd: upd_ops.Ports | None = None,
                 report: report_ops.Ports | None = None) -> None:
        """`actor` — актор текущего вызова у всех модулей. `cfg` — документа
        конфигурации с сервера (аплинк и смена ключей линка — его части), `join` —
        сопряжения, `keep` — копии настроек на сервере, `upd` — команды
        обновления, `report` — доклада серверу: порты над прежним агентом (соседи,
        хост, база прежнего слоя). Порт не назван — модуля в сборке нет."""
        self.kernel: Final = kernel
        self.clock: Final = clock
        self.identity: Final = Identity(kernel, clock=clock, actor=actor, completes={},
                                        profiled=lambda participant: False)
        self.access: Final = Access(identity=self.identity, owners=_NoOwners(), actor=actor, snapshot=kernel.snapshot)
        self.cfg: Final = None if cfg is None else cfg_ops.Cfg(clock=clock, ports=cfg)
        self.join: Final = None if join is None else join_ops.Join(clock=clock, ports=join)
        self.keep: Final = None if keep is None else keep_ops.Keep(clock=clock, ports=keep)
        self.upd: Final = None if upd is None else upd_ops.Upd(clock=clock, ports=upd)
        self.report: Final = None if report is None else report_ops.Report(clock=clock, ports=report)
