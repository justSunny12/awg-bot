"""ops.py — пометка устройства шлюзом по claim канала, снятие слота, подпись и
предпочтительный слот, локальные подсети слота, политика слотов.

Тела — функциями по частям (`_claim`, `_remove`, `_lan`); здесь — исполнитель с
прежними именами для прежнего слоя (ответы — прежние объекты и словари, отказы —
`ServiceError` прежними словами) и операции договора слотов `remove`, `prefer`,
`label`, `lan_nets` в его типах.
"""
from __future__ import annotations

from typing import Any, Final, Optional

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots._host import host_only
from awgbot.agent.slots.acts.model import LanPut, LanRefused, LanText, Removed
from awgbot.agent.slots.link._ports import Ports
from awgbot.agent.slots.link.store import Store
from awgbot.agent.slots.mark import _claim, _lan, _remove
from awgbot.agent.slots.model import LAN_NEEDED, LAN_REFUSED, NO_SLOT, SWITCH, Label, SlotId, Twin
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4

__all__ = ["Mark"]

_REFUSED_SHOWN = 3                     # отказ «ни одной годной» несёт первые отказы — их и показывает экран


def _no_slot() -> ApiError:
    return ApiError("failed", {"why": NO_SLOT})


def _refused(r: _lan.Refusal) -> LanRefused:
    return LanRefused(entry=r.raw[:64], why=r.why, other=r.other[:64], twin=r.twin[:64],  # type: ignore[arg-type]
                      other_twin=r.other_twin[:64])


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
    def remove(self, slot: SlotId) -> Removed:
        """Снятие слота (`remove_slot`) в типах договора. Отказ перекладки трафика на другой слот —
        `switch` с ответом обвязки: слот на месте. Сверх снятия ответ называет, несёт ли трафик
        другой слот, и строку токена бота, которую не удалось убрать из файла окружения."""
        host_only(self.p.setup.guest())                  # скрипт линка, файервол и политика — хост основы
        if self.p.rows.gateway(int(slot)) is None:
            raise _no_slot()
        refused: tuple[type[BaseException], ...] = (ServiceError, *self.p.h.routing_error())
        try:
            prev = self.remove_slot(int(slot))
        except refused as e:
            raise ApiError("failed", {"why": SWITCH, "detail": str(e)}) from None
        dev_id = getattr(prev, "id", None)
        if dev_id is None:
            return Removed(device=None, name="", active=False, token_var="", token_path="")
        var, path = ("", "")
        if self.p.h.gw_bot_token(int(slot)):
            # запись env не удалась — строку человек убирает сам: что и где
            var, path = self.p.h.gw_token_env_info(int(slot))
        now = self.p.h.active_gateway()
        active = now is not None and any(int(g.id) == int(now.id) for g in self.p.rows.gateways())
        return Removed(device=int(dev_id), name=str(getattr(prev, "name", "") or "")[:256], active=active,
                       token_var=str(var)[:64], token_path=str(path)[:256])

    def prefer(self, slot: SlotId | None) -> None:
        try:
            self.set_preferred(None if slot is None else int(slot))
        except ServiceError:
            raise _no_slot() from None

    def label(self, slot: SlotId, label: Label) -> None:
        if self.p.rows.gateway(int(slot)) is None:
            raise _no_slot()
        self.set_label(int(slot), label)

    def lan_nets(self, slot: SlotId, text: LanText) -> LanPut:
        """Разбор и запись подсетей — то же, что `set_lan_subnets`, отказы кодами: слота нет —
        `no_slot`; убрать все при VPN-транзите — `lan_needed`; ни одной годной — `lan_refused` с
        первыми отказами в `data.refused` (список слота прежний)."""
        host_only(self.p.setup.guest())                  # адреса в туннеле — таблица у службы хоста
        gw = self.p.rows.gateway(int(slot))
        if gw is None:
            raise _no_slot()
        raw = (text or "").strip()
        if gw.lan_mode and _lan.blank(raw):
            # без подсети скрипт обвязки не найдёт свой интерфейс — бандл ушёл бы в отказ
            raise ApiError("failed", {"why": LAN_NEEDED})
        kept: list[str] = []
        rejected: list[_lan.Refusal] = []
        if not _lan.blank(raw):
            kept, rejected = _lan.sort_out(self, gw, raw)
            if not kept:
                # ни одной годной подсети — прежние не трогаем: иначе опечатка
                # стирала бы список и обходила запрет при VPN-транзите
                shown = [_refused(r) for r in rejected[:_REFUSED_SHOWN]]
                raise ApiError("failed", {"why": LAN_REFUSED, "refused": [
                    {"entry": r.entry, "why": r.why, "other": r.other, "twin": r.twin, "other_twin": r.other_twin}
                    for r in shown]})
        twins = _lan.write(self, gw, kept)
        return LanPut(kept=[Net4(k) for k in kept], refused=[_refused(r) for r in rejected],
                      twins=[Twin(real=str(r)[:64], twin=str(t)[:64]) for r, t in twins])
