"""ops.py — слоты шлюзов на сервере: строки слотов, имена для текстов, линк и его
скрипт, пинг, состояние для экранов, расхождение конфигурации по снимку канала.

Тела — функциями по частям (`_rows`, `_ping`, `_screen`, `_script`, `_drift`);
здесь — исполнитель с прежними именами для прежнего слоя (ответы — прежние
объекты и словари, отказы — `ServiceError` прежними словами) и операции договора
слотов `list`, `get` в его типах.

Состав слотов для автомата, активный слот и переключение — маршрутизации: слоты
спрашивают её портом `Hooks` в прежней форме вызова.
"""
from __future__ import annotations

from typing import Any, Final, Optional

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.transit import Notification
from awgbot.agent.slots.link import _drift, _ping, _rows, _screen, _script
from awgbot.agent.slots.link._ports import HostError, HostUnavailable, Ports, Rec, ScriptError
from awgbot.agent.slots.link.live import Live
from awgbot.agent.slots.link.store import Store, slot_key
from awgbot.agent.slots.model import NO_SLOT, Join, Slot, SlotId, Slots
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment, Net4, Port

__all__ = ["HostError", "HostUnavailable", "Link", "Ports", "ScriptError"]

# состояния записи сопряжения → стадия договора; «linked» — ключи сменены, итог ещё не пришёл
_JOIN_STAGE: Final = {"waiting": "issued", "connected": "connected", "accepted": "accepted", "linked": "accepted",
                      "closing": "closing"}


class Link:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final = events                   # о слотах администратору — событиями очереди
        self.live: Final = ports.live if ports.live is not None else Live()
        self.ping_failed: Final[dict[int, float]] = self.live.ping_failed   # слот → когда пинг отказал (память процесса)

    # ── общее ───────────────────────────────────────────────────────────────
    @staticmethod
    def slot_key(name: str, slot: int | str) -> str:
        return slot_key(name, slot)

    def age(self, iso: str) -> float:
        """Секунд от момента хранения до «сейчас» по абсолютному времени; не разбирается — `ValueError`."""
        return self.clock.now().timestamp() - self.clock.parse(iso).timestamp()

    # ── маршрутизация: активный слот и переключение ─────────────────────────
    def active_gateway(self) -> Any:
        return self.p.h.active_gateway()

    def switch(self, slot_id: int, *, manual: bool, wait: bool = False) -> Any:
        return self.p.h.gateway_switch(slot_id, manual=manual, wait=wait)

    # ── слоты ───────────────────────────────────────────────────────────────
    def preferred_gateway(self) -> Any:
        return _rows.preferred_gateway(self)

    def first_slot(self) -> Any:
        return _rows.first_slot(self)

    def gw_slot(self, slot_id: Optional[int]) -> Any:
        return _rows.gw_slot(self, slot_id)

    def trusted_ips(self) -> set[str]:
        return _rows.trusted_ips(self)

    def gw_name(self, gw: Any) -> Any:
        return _rows.gw_name(self, gw)

    def gw_display(self, gw: Any) -> Any:
        return _rows.display(self, gw)

    def gw_display_h(self, gw: Any) -> str:
        return _rows.display_h(self, gw)

    def card_link(self, gw: Any, label: str = "в карточке шлюза") -> str:
        return _rows.card_link(self, gw, label)

    @staticmethod
    def virtual(gw: Any) -> bool:
        return _rows.virtual(gw)

    def gw_link(self, gw: Any) -> str:
        return _rows.gw_link(self, gw)

    def next_slot(self) -> tuple[int, str, int, str]:
        return _rows.next_slot(self)

    def slot_add(self, device_id: int, link_if: str, port: int, cidr: str, *, slot_id: int) -> Any:
        return _rows.slot_add(self, device_id, link_if, port, cidr, slot_id=slot_id)

    def device_replace(self, slot_id: int, device_id: int) -> None:
        _rows.device_replace(self, slot_id, device_id)

    def uplink_conf(self, dev: Any) -> str:
        return _rows.uplink_conf(self, dev)

    def ssh_allow(self) -> list[str]:
        return _rows.ssh_allow(self)

    # ── пинг и внешний адрес ────────────────────────────────────────────────
    def ping_forget(self, slot_id: int) -> None:
        _ping.ping_forget(self, slot_id)

    def cached(self, key: str, slot_id: int) -> Optional[tuple[str, str]]:
        return _ping.cached(self, key, slot_id)

    def external_ip(self, slot_id: int) -> Optional[str]:
        return _ping.external_ip(self, slot_id)

    def ping_cached(self, slot_id: int) -> Optional[tuple[int, str]]:
        return _ping.ping_cached(self, slot_id)

    def ping(self, slot_id: int) -> Optional[int]:
        return _ping.ping(self, slot_id)

    def ping_failed_recently(self, slot_id: int) -> bool:
        return _ping.ping_failed_recently(self, slot_id)

    # ── экраны ──────────────────────────────────────────────────────────────
    def gateway_states(self) -> list[dict[str, Any]]:
        return _screen.gateway_states(self)

    def screen_state(self, slot_id: int, *, lazy_ping: bool = True, fleet: bool = True) -> dict[str, Any]:
        return _screen.screen_state(self, slot_id, lazy_ping=lazy_ping, fleet=fleet)

    # ── скрипт линка ────────────────────────────────────────────────────────
    def run_link_script(self, mode: str, env: Rec | None = None) -> None:
        _script.run_link_script(self, mode, env)

    def units_migrate(self) -> bool:
        return _script.units_migrate(self)

    def links_adopt(self) -> list[str]:
        return _script.links_adopt(self)

    def sync_link_ports(self) -> list[Notification]:
        return _script.sync_link_ports(self)

    def firewall_refresh(self, strict: bool = False) -> None:
        _script.firewall_refresh(self, strict)

    def slot_env(self, gw: Any) -> Rec:
        return _script.slot_env(self, gw)

    # ── расхождение конфигурации ────────────────────────────────────────────
    def drift_pending(self, g: Any, items: list[Any]) -> list[Any]:
        return _drift.pending(self, g, items)

    def drift_note(self, g: Any) -> Optional[Notification]:
        return _drift.note(self, g)

    def drift_text(self, g: Any, pending: list[Any], full: list[Any]) -> str:
        return _drift.text(self, g, pending, full)

    def drift_view(self, slot_id: int) -> dict[str, Any]:
        return _drift.view(self, slot_id)

    def drift_admin_lines(self, g: Any, limit: int | None = None) -> list[str]:
        return _drift.admin_lines(self, g, limit)

    def bundle_drift_notes(self) -> list[Notification]:
        return _drift.bundle_drift_notes(self)

    # ── договор ─────────────────────────────────────────────────────────────
    def _slot(self, row: Any, st: dict[str, Any]) -> Slot:
        age = st.get("handshake_age")
        rec: Rec = self.p.nb.gwjoin(int(row.id)) if self.p.nb.has("gwjoin") else {}
        stage = _JOIN_STAGE.get(str(rec.get("state") or ""))
        join = None
        if rec.get("id") and stage is not None:
            left = max(0, min(3, 3 - int(rec.get("attempts") or 0)))
            join = Join(id=str(rec["id"]), kind=rec.get("kind") or "new", stage=stage,  # type: ignore[arg-type]
                        expires_at=Moment(str(rec.get("expires") or "")), left=left)
        return Slot(id=int(row.id), device=int(row.device_id), link_if=IfName(str(row.link_if)), link_port=Port(int(row.link_port)),
                    link_cidr=Net4(str(row.link_cidr)), preferred=bool(row.preferred), label=str(row.label or ""),
                    lan_subnets=[Net4(str(n)) for n in row.lan_subnets or []], lan_mode=bool(row.lan_mode),
                    created_at=Moment(str(row.created_at)), online=bool(self.p.nb.gwlink_session(int(row.id))),
                    link_ok=st.get("link_ok"), handshake_age=None if age is None else max(0, int(age)), join=join)

    def row_slot(self, row: Any, st: dict[str, Any]) -> Slot:
        """Слот договора из строки слота и её записи `gateway_states` (виды экранов слотов)."""
        return self._slot(row, st)

    def list(self) -> Slots:
        return [self._slot(st["gateway"], st) for st in self.gateway_states()]

    def get(self, slot: SlotId) -> Slot:
        st = next((x for x in self.gateway_states() if x["gateway"].id == int(slot)), None)
        if st is None:
            raise ApiError("failed", {"why": NO_SLOT})
        return self._slot(st["gateway"], st)
