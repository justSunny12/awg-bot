"""ops.py — набор обновлений: исполнитель частей модуля.

Тела — функциями по частям (`_plan`, `_order`, `_outside`); здесь — исполнитель с
прежними именами без приставки области для прежнего слоя (ответы — прежние словари
и итог такта `Out`, уведомления — фактами) и операции договора набора типами
договора (`fleet_*`, `slot_drop`), отказы — `failed{why}` кодами договора.

Откат набора, шаг сервера над собой и переход на выпуск копии — в прежнем слое:
тело зовёт их портом `Hooks`, они правят тот же ход и тот же итог такта.
"""
from __future__ import annotations

from typing import Any, Final, NoReturn, Optional

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.model import SlotId
from awgbot.agent.updates.fleet import _contract, _order, _outside, _plan
from awgbot.agent.updates.fleet._common import ACTIVE_RUN, RUN_KEY, Out, Rec
from awgbot.agent.updates.fleet._ports import Ports
from awgbot.agent.updates.fleet.store import Store
from awgbot.agent.updates.model import (GUEST, Ack, CommandKind, FleetCard, FleetOut, FleetPlan, RunProgress, Tag,
                                        UpdBody)
from awgbot.proto.errors import ApiError

__all__ = ["Fleet", "Ports"]


def _failed(why: str) -> NoReturn:
    raise ApiError("failed", {"why": why})


class Fleet:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports

    # ── ход и шлюз в наборе ──────────────────────────────────────────────────
    def run(self) -> Rec:
        return self.store.get_dict(RUN_KEY)

    def run_set(self, run: Rec) -> None:
        self.store.put_dict(RUN_KEY, run)

    def slot(self, slot: int) -> Rec:
        return self.store.get_dict(self.p.slots.state_key(slot))

    def slot_set(self, slot: int, data: Rec) -> None:
        self.store.put_dict(self.p.slots.state_key(slot), data)

    def running(self) -> bool:
        return self.p.hooks.run().get("state") in ACTIVE_RUN

    # ── выпуски и план ───────────────────────────────────────────────────────
    def releases(self) -> Optional[list[Any]]:
        """Сохранённый список выпусков своей установки (без сети) или None — проверки не было."""
        return self.p.selfupdate.cached()

    def release_of(self, tag: str) -> Any:
        return _plan.release_of(self, tag)

    def server_release_build(self) -> bool:
        return _plan.server_release_build(self)

    def release(self) -> str:
        return _plan.release(self)

    def gw_target(self, release: str = "") -> Any:
        return _plan.gw_target(self, release)

    def pick(self, installed: tuple[int, ...], releases: list[Any], ceiling: Optional[int]) -> Any:
        return _plan.pick(self, installed, releases, ceiling)

    def target(self) -> Any:
        return _plan.target(self)

    def gateway_versions(self) -> set[tuple[int, ...]]:
        return _plan.gateway_versions(self)

    def gateways(self) -> list[Rec]:
        return _plan.gateways(self)

    def server_step(self, target: Any) -> tuple[Any, bool]:
        return _plan.server_step(self, target)

    def plan(self, target: Any = None) -> Rec:
        return _plan.plan(self, target)

    def run_plan(self) -> Rec:
        return _plan.run_plan(self)

    def progress(self) -> Optional[Rec]:
        return _plan.progress(self)

    def card(self, slot: int) -> Rec:
        return _plan.card(self, slot)

    # ── ход вперёд ───────────────────────────────────────────────────────────
    def start(self, tag: str) -> str:
        return _order.start(self, tag)

    def links_busy(self) -> bool:
        return _order.links_busy(self)

    def set_message(self, chat: int, message: int) -> None:
        _order.set_message(self, chat, message)

    def tick(self) -> Out:
        return _order.tick(self)

    def expect(self, run: Rec, gws: list[Rec]) -> None:
        _order.expect(self, run, gws)

    def expect_view(self, run: Rec, gws: list[Rec]) -> Rec:
        return _order.expect_view(self, run, gws)

    def expecting(self, run: Rec, gws: list[Rec]) -> bool:
        return _order.expecting(self, run, gws)

    def commit(self, run: Rec, out: Out) -> Out:
        return _order.commit(self, run, out)

    def ack(self, slot: int, msg: Rec) -> Out:
        return _order.ack(self, slot, msg)

    # ── вне хода ─────────────────────────────────────────────────────────────
    def hello(self, slot: int) -> Out:
        return _outside.hello(self, slot)

    def needs_tick(self) -> bool:
        return _outside.needs_tick(self)

    def delivered(self, slot: int, what: str, body: Rec) -> None:
        _outside.delivered(self, slot, what, body)

    def release_set(self, tag: str) -> None:
        _outside.release_set(self, tag)

    # ── операции договора ────────────────────────────────────────────────────
    def _host(self) -> None:
        """Набор — дело основы на её хосте: гостевой экземпляр им не управляет."""
        if self.p.setup.guest():
            _failed(GUEST)

    def _refused(self, e: ServiceError) -> NoReturn:
        """Отказ резерва прежними словами — данными договора; не резерв — как есть."""
        data = self.p.reserve.refusal()
        if data is None:
            raise e
        raise ApiError("failed", data) from None

    def fleet_plan(self, target: Tag = "") -> FleetPlan:
        self._host()
        tgt = _plan.release_of(self, target) if target else None
        d = _plan.plan(self, tgt)
        r = d["run"]
        mt = _plan.main_target(self, tgt)
        return _contract.plan(
            self, d, settled=self.p.hooks.server_settled(),
            wait_text=str(self.p.memory.wait_noted().get(str(r.get("id") or ""), "") or ""),
            expect=_order.expect_view(self, r, _plan.gateways(self)) if r.get("state") == "running" else {},
            shift=self.p.reserve.after(mt.tag, mt.compat_floor()) if mt is not None else {})

    def fleet_progress(self) -> RunProgress | None:
        return _contract.progress(_plan.progress(self))

    def fleet_card(self, slot: SlotId) -> FleetCard | None:
        self._host()
        return _contract.card(self, _plan.card(self, slot))

    def fleet_running(self) -> bool:
        self._host()
        return self.running()

    def fleet_release(self) -> Tag:
        return _plan.release(self)

    def fleet_gw_target(self, release: Tag = "") -> Tag | None:
        got = _plan.gw_target(self, release)
        return str(got.tag) if got is not None else None

    def fleet_start(self, tag: Tag) -> None:
        self._host()
        try:
            why = _order.start(self, tag)
        except ServiceError as e:
            self._refused(e)
        if why:
            _failed(why)

    def fleet_retry(self) -> None:
        self._host()
        try:
            why = self.p.hooks.retry()
        except ServiceError as e:
            self._refused(e)
        if why:
            _failed(why)

    def fleet_gw_retry(self, slot: SlotId) -> None:
        self._host()
        why = self.p.hooks.gw_retry(slot)
        if why:
            _failed(why)

    def fleet_tick(self) -> FleetOut:
        self._host()
        return _contract.out(_order.tick(self))

    def fleet_hello(self, slot: SlotId) -> FleetOut:
        self._host()
        return _contract.out(_outside.hello(self, slot))

    def fleet_ack(self, slot: SlotId, msg: Ack) -> FleetOut:
        self._host()
        return _contract.out(_order.ack(self, slot, {"id": msg.id, "state": msg.state, "step": msg.step,
                                                     "error": msg.error}))

    def fleet_delivered(self, slot: SlotId, what: CommandKind, body: UpdBody) -> None:
        _outside.delivered(self, slot, what, {"id": body.id})

    def fleet_message_put(self, chat: int, message: int) -> None:
        self._host()
        _order.set_message(self, chat, message)

    def slot_drop(self, slot: SlotId) -> None:
        self.slot_set(slot, {})
