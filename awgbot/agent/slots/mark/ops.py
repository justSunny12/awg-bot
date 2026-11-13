"""ops.py — пометка устройства шлюзом по claim канала, снятие слота, подпись и
предпочтительный слот, локальные подсети слота, политика слотов.

Тела — функциями по частям (`_claim`, `_remove`, `_lan`); здесь — исполнитель с
прежними именами для прежнего слоя (ответы — прежние объекты и словари, отказы —
`ServiceError` прежними словами) и операции договора слотов `remove`, `prefer`,
`label` в его типах.
"""
from __future__ import annotations

from typing import Any, Final, Optional

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots._host import host_only
from awgbot.agent.slots.link._ports import Ports
from awgbot.agent.slots.link.store import Store
from awgbot.agent.slots.mark import _claim, _lan, _remove
from awgbot.agent.slots.model import NO_SLOT, Label, SlotId
from awgbot.proto.errors import ApiError

__all__ = ["Mark"]


def _no_slot() -> ApiError:
    return ApiError("failed", {"why": NO_SLOT})


class Mark:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        # снятие слота снимает и ждущие события о нём; сборка без очереди — выпуск строкой журнала
        self.events: Final[Emitter] = events if events is not None else LogEmitter()

    def age(self, iso: str) -> float:
        """Секунд от момента хранения до «сейчас» по абсолютному времени; не разбирается — `ValueError`."""
        return self.clock.now().timestamp() - self.clock.parse(iso).timestamp()

    # ── пометка ─────────────────────────────────────────────────────────────
    def nonce_seen(self, nonce: str) -> bool:
        return _claim.nonce_seen(self, nonce)

    def claim(self, token: str) -> dict[str, Any]:
        return _claim.claim(self, token)

    def candidates(self) -> list[Any]:
        return _claim.candidates(self)

    # ── снятие ──────────────────────────────────────────────────────────────
    def slot_forget(self, slot_id: int) -> None:
        _remove.slot_forget(self, slot_id)

    def smb_tunnel_after_remove(self, last: bool) -> None:
        _remove.smb_tunnel_after_remove(self, last)

    def removed_journal_add(self, gw: Any, dev: Any) -> None:
        _remove.removed_journal_add(self, gw, dev)

    def remove_slot(self, slot_id: Optional[int] = None) -> Optional[object]:
        return _remove.remove(self, slot_id)

    def set_preferred(self, slot_id: Optional[int]) -> None:
        _remove.set_preferred(self, slot_id)

    def set_label(self, slot_id: int, label: str) -> None:
        _remove.set_label(self, slot_id, label)

    # ── подсети и политика ──────────────────────────────────────────────────
    def set_lan_subnets(self, slot_id: int, raw: str) -> dict[str, Any]:
        return _lan.set_lan_subnets(self, slot_id, raw)

    def slots_policy(self) -> list[tuple[int, str]]:
        return _lan.slots_policy(self)

    def ensure_policy(self) -> None:
        _lan.ensure_policy(self)

    # ── договор ─────────────────────────────────────────────────────────────
    def remove(self, slot: SlotId) -> DeviceId | None:
        host_only(self.p.setup.guest())                  # скрипт линка, файервол и политика — хост основы
        if self.p.rows.gateway(int(slot)) is None:
            raise _no_slot()
        prev = self.remove_slot(int(slot))
        dev_id = getattr(prev, "id", None)
        return None if dev_id is None else int(dev_id)

    def prefer(self, slot: SlotId | None) -> None:
        try:
            self.set_preferred(None if slot is None else int(slot))
        except ServiceError:
            raise _no_slot() from None

    def label(self, slot: SlotId, label: Label) -> None:
        if self.p.rows.gateway(int(slot)) is None:
            raise _no_slot()
        self.set_label(int(slot), label)
