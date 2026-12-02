"""ops.py — исполнение договора модуля routing: операции над телами пакета (`engine`, `access`, `domains`,
`lists`, `live`, `sync`). Отказ службы хоста отпускается как есть (`HostRefused` → общая форма хука
диспетчера)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import doctor as doctor_mod
from awgbot.agent.routing import engine, lists, sync
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.access import grants, subject
from awgbot.agent.routing.domains import ops as domains_ops
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import probes, window
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.model import (ENABLED, LINE, NO_SLOT, PROBE_TRY_S, UP_STREAK, Active, Changed, DeviceSwitch,
                                        Doctor, Domain, DomainsAdded, Engine, Entry, Grant, Lists, Monitor, Probe,
                                        SlotHealth, Standing, Subject, Switch, Verdict)
from awgbot.agent.routing.store import ACTIVE, HOLD, SWITCHED
from awgbot.agent.slots.model import Slot, SlotId, SlotRoute
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Seconds

log = logging.getLogger("awgbot.agent.routing")

_VERDICTS: Final[tuple[Verdict, ...]] = ("ok", "path", "down")


def _moment(epoch: str) -> Moment | None:
    if not epoch.isdigit():
        return None
    return Moment(datetime.fromtimestamp(int(epoch), STORE_TZ).isoformat(timespec="seconds"))


class Routing:
    def __init__(self, core: Core) -> None:
        self._core: Final = core

    # ── слоты выбора ─────────────────────────────────────────────────────────
    def _rows(self) -> tuple[list[Slot], list[Cand]]:
        rows = self._core.slots.list()
        return rows, act_mod.cands(self._core, rows)

    def _health(self, g: Cand) -> SlotHealth:
        c = self._core
        row = c.store.slot(g.slot)
        if g.replacing:
            standing: Standing = "unavailable"                      # факт, а не замер: в замене слот не меряется
        elif not window.of(c, g):
            standing = "unknown"
        elif window.dead(c, g):
            standing = "dead"
        elif window.unavailable(c, g):
            standing = "unavailable"
        else:
            standing = "alive" if row.up >= UP_STREAK else "unknown"
        got = c.mem.verdicts.get(g.slot)
        verdict: Verdict | None = next((v for v in _VERDICTS if v == got), None)
        return SlotHealth(slot=SlotId(g.slot), standing=standing, verdict=verdict,
                          bad_for=Seconds(window.bad_ticks(c, g) * c.probe_seconds()),
                          down_since=_moment(row.down_since), up_streak=row.up, stable=row.up >= UP_STREAK)

    def _pick(self, slot: SlotId) -> tuple[Cand, list[Cand]]:
        rows, found = self._rows()
        if any(int(s.id) == int(slot) and not s.usable for s in rows):
            raise ApiError("failed", {"why": LINE, "slot": int(slot)})
        cand = next((g for g in found if g.slot == int(slot)), None)
        if cand is None:
            raise ApiError("failed", {"why": NO_SLOT})
        return cand, found

    # ── доступ целиком ───────────────────────────────────────────────────────
    def engine(self) -> Engine:
        return engine.engine(self._core)

    def active(self) -> Active:
        c = self._core
        rows, found = self._rows()
        raw = c.store.get(ACTIVE)
        carried = act_mod.foreign(raw, rows)
        act = act_mod.active(c, found)
        slot = carried if carried is not None else (act.slot if act is not None else None)
        hold = c.store.get(HOLD)
        switched = c.store.get(SWITCHED)
        return Active(slot=None if slot is None else SlotId(slot),
                      switched_at=Moment(switched) if switched else None,
                      hold=SlotId(int(hold)) if hold.isdigit() else None)

    def slot(self, slot: SlotId) -> SlotHealth:
        cand, _found = self._pick(slot)
        return self._health(cand)

    def slots(self) -> list[SlotHealth]:
        _rows, found = self._rows()
        act = act_mod.active(self._core, found)
        order = sorted(found, key=lambda g: act is None or g.slot != act.slot)
        return [self._health(g) for g in order]

    def monitor(self) -> Monitor:
        return engine.monitor(self._core)

    def doctor(self) -> Doctor:
        return doctor_mod.doctor(self._core)

    def provision(self) -> None:
        c = self._core
        engine.provision(c)
        # обвязка встала: включённый доступ работает с этого вызова, а не со следующего такта сверки; первое
        # развёртывание (линк процессу ещё не известен) сверка пропускает сама. Шаги прошли и линк записан —
        # отказ сверки развёртывание не отменяет, её доведёт такт
        try:
            sync.reconcile(c)
        except (HostRefused, ApiError) as e:
            log.warning("routing: сверка после развёртывания: %s", e)

    def enabled_put(self, on: bool) -> Engine:
        c = self._core
        c.conf.put(ENABLED, bool(on))
        sync.reconcile(c)
        return engine.engine(c)

    def probe(self) -> Probe | None:
        c = self._core
        _rows, found = self._rows()
        if not found or not engine.available(c):
            return None
        act = act_mod.active(c, found)
        if act is None:
            return None
        verdict, ms = probes.probe(c, c.fwmark(), PROBE_TRY_S, lambda: probes.link_age(c, act))
        return Probe(verdict=verdict, slot=SlotId(act.slot), ms=ms)

    def switch(self, slot: SlotId) -> None:
        c = self._core
        cand, found = self._pick(slot)
        prev = act_mod.active(c, found)
        if prev is not None and prev.slot == cand.slot:
            return
        # о своём действии администратору не говорится: события у ручного переключения нет
        act_mod.switch(c, cand, found, manual=True)

    def release(self, slot: SlotId) -> None:
        act_mod.release(self._core, int(slot))

    def slot_policy_put(self, route: SlotRoute) -> None:
        c = self._core
        act_mod.missed(f"политика слота {route.slot}", c.host.slot_put(c.table(), int(route.slot), str(route.link),
                                                                       None))
        # постановка по устаревшему чтению состава после ухода слота: такт увидит номер и снимет его таблицу
        if c.mem.tables is not None:
            c.mem.tables.add(int(route.slot))

    def table(self) -> int:
        return self._core.table()

    # ── разрешение и устройства ──────────────────────────────────────────────
    def grants(self) -> list[Grant]:
        return grants.grants(self._core)

    def grant(self, profile: ProfileId) -> Grant:
        return grants.grant(self._core, profile)

    def grants_put(self, profiles: list[ProfileId], allowed: bool) -> Changed:
        return grants.grants_put(self._core, profiles, allowed)

    def subject(self, profile: ProfileId) -> Subject:
        return subject.subject(self._core, profile)

    def subjects(self) -> list[Subject]:
        return subject.subjects(self._core)

    def device(self, device: DeviceId) -> Switch:
        return subject.device(self._core, device)

    def subject_put(self, profile: ProfileId, changes: list[DeviceSwitch]) -> int:
        return subject.subject_put(self._core, profile, changes)

    # ── личный список ────────────────────────────────────────────────────────
    def domains(self, profile: ProfileId) -> list[Domain]:
        return domains_ops.domains(self._core, profile)

    def domains_add(self, profile: ProfileId, entries: list[Entry]) -> DomainsAdded:
        return domains_ops.add(self._core, profile, entries)

    def domain_remove(self, profile: ProfileId, domain: Domain) -> bool:
        return domains_ops.remove(self._core, profile, domain)

    def domains_clear(self, profile: ProfileId) -> int:
        return domains_ops.clear(self._core, profile)

    # ── общие списки ─────────────────────────────────────────────────────────
    def lists(self) -> Lists:
        return lists.lists(self._core)

    def lists_refresh(self) -> Lists:
        return lists.refresh(self._core)


__all__ = ["Routing"]
