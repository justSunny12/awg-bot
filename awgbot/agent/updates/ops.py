"""ops.py — исполнитель договора модуля обновлений поверх его частей.

Каждая операция уходит своей части: своя установка (`self/`), набор шлюзов
(`fleet/`), переход на выпуск копии (`copyrel/`). Части уже отвечают типами
договора и отказывают его кодами; здесь только раздача — ни состояния, ни своих
решений, поэтому прежний слой, который зовёт части напрямую, видит те же тела.

Старт процесса (`on_start`) — у своей установки: она в одном вызове принимает
digest установленного выпуска, один раз подводит итог своего обновления и затем
отдаёт такт набора на старте (разбор отката сервера сторожем) — в том же порядке,
в каком их проходит старт службы.
"""
from __future__ import annotations

from typing import Annotated, Final

from awgbot.agent.slots.model import SlotId
from awgbot.agent.updates import api
from awgbot.agent.updates.copyrel.ops import CopyRelease
from awgbot.agent.updates.fleet.ops import Fleet
from awgbot.agent.updates.model import (Ack, CheckFacts, Checked, CommandKind, Digest, Fetched, FleetCard, FleetOut,
                                        FleetPlan, MessageRef, PrevSwept, ReleasePlan, ReleaseRef, RunId, RunProgress,
                                        StartFacts, Tag, UpdatesState, UpdBody)
from awgbot.agent.updates.self.ops import SelfUpdate
from awgbot.proto.types import Max, Min

__all__ = ["Updates"]


class Updates:
    def __init__(self, *, own: SelfUpdate, fleet: Fleet, copy: CopyRelease) -> None:
        """`own` — своя установка, `fleet` — набор шлюзов, `copy` — переход на
        выпуск копии."""
        self.own: Final = own
        self.fleet: Final = fleet
        self.copy: Final = copy

    # ── своя установка ────────────────────────────────────────────────────────
    def state(self) -> UpdatesState:
        return self.own.state()

    def available(self) -> Tag:
        return self.own.available_tag()

    def check(self) -> Checked:
        return self.own.check()

    def mute(self, on: bool) -> None:
        self.own.mute(on)

    def restart(self) -> None:
        self.own.restart()

    # ── набор: что видно ──────────────────────────────────────────────────────
    def fleet_plan(self, target: Tag = "") -> FleetPlan:
        return self.fleet.fleet_plan(target)

    def fleet_progress(self) -> RunProgress | None:
        return self.fleet.fleet_progress()

    def fleet_card(self, slot: SlotId) -> FleetCard | None:
        return self.fleet.fleet_card(slot)

    def fleet_running(self) -> bool:
        return self.fleet.fleet_running()

    def fleet_release(self) -> Tag:
        return self.fleet.fleet_release()

    def fleet_gw_target(self, release: Tag = "") -> Tag | None:
        return self.fleet.fleet_gw_target(release)

    # ── набор: действия администратора ────────────────────────────────────────
    def fleet_start(self, tag: Tag) -> None:
        self.fleet.fleet_start(tag)

    def fleet_retry(self) -> None:
        self.fleet.fleet_retry()

    def fleet_gw_retry(self, slot: SlotId) -> None:
        self.fleet.fleet_gw_retry(slot)

    # ── соседям и тактам своего процесса ──────────────────────────────────────
    def apply(self, target: ReleaseRef, hold: RunId = "") -> None:
        self.own.apply(target, hold)

    def tick_check(self) -> CheckFacts:
        return self.own.tick_check()

    def on_start(self) -> StartFacts:
        return self.own.on_start()

    def fleet_tick(self) -> FleetOut:
        return self.fleet.fleet_tick()

    def fleet_hello(self, slot: SlotId) -> FleetOut:
        return self.fleet.fleet_hello(slot)

    def fleet_ack(self, slot: SlotId, msg: Ack) -> FleetOut:
        return self.fleet.fleet_ack(slot, msg)

    def fleet_delivered(self, slot: SlotId, what: CommandKind, body: UpdBody) -> None:
        self.fleet.fleet_delivered(slot, what, body)

    def prev_sweep(self) -> PrevSwept:
        return self.own.prev_sweep()

    def alive(self, reason: Annotated[str, Max(120)]) -> bool:
        return self.own.alive(reason)

    def slot_drop(self, slot: SlotId) -> None:
        self.fleet.slot_drop(slot)

    def after_restore(self, version: Tag) -> None:
        self.copy.after_restore(version)

    def release_plan(self, version: Tag, digest: Digest) -> ReleasePlan:
        return self.copy.release_plan(version, digest)

    def release_fetch(self, plan: ReleasePlan) -> Fetched:
        return self.copy.release_fetch(plan)

    # ── сообщения в чате за бота ──────────────────────────────────────────────
    def reports_put(self, chat: int, message: Annotated[int, Min(1)]) -> None:
        self.own.reports_put(chat, message)

    def reports_pop(self) -> list[MessageRef]:
        return self.own.reports_pop()

    def restart_wait_put(self, chat: int, message: Annotated[int, Min(1)]) -> None:
        self.own.restart_wait_put(chat, message)

    def restart_wait_pop(self) -> MessageRef | None:
        return self.own.restart_wait_pop()

    def fleet_message_put(self, chat: int, message: Annotated[int, Min(1)]) -> None:
        self.fleet.fleet_message_put(chat, message)


def _conforms(u: Updates) -> api.Api:
    """Строгая проверка типов сверяет подписи исполнителя с договором."""
    return u
