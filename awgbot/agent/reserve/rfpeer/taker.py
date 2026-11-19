"""taker.py — сторона, которая берёт: слот «шлюзы второго сервера» (`RF_PEER_ID`, линк пары) — запасной в выборе
активного у `routing` (порт `routing.Spare`), и его жизнь по такту.

Слот есть, пока пара есть, свои шлюзы есть, РФ-доступ задействован, вторая сторона даёт шлюзы (её последнее `st`) и
линк пары жив (рукопожатие не старше `HANDSHAKE_MAX_S`, чтение — не чаще `ALIVE_CACHE_S`). Пропал при несущем трафик —
`routing.release`: свои живы — «РФ-доступ обратно», мертвы — «пропал» один раз на причину. Разрешённые адреса пира
линка пары — широкие, пока слот есть, узкие — когда пропал (сначала узкие, потом разделы файервола без входа «до
established»). Правил маршрутизации подпакет не ставит: политику слота и правило линка пары ведёт `routing`.
"""
from __future__ import annotations

import logging
import random
import threading
from dataclasses import replace
from datetime import datetime
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.reserve.rfpeer.api import Pair, Session
from awgbot.agent.reserve.rfpeer.model import ALIVE_CACHE_S, RF_PEER_ID, STANDBY_JITTER, LostWhy
from awgbot.agent.reserve.rfpeer.needs import Peers, Routing, Slots
from awgbot.agent.reserve.rfpeer.record import Lost, Rec, Store
from awgbot.agent.reserve.zone.model import RF_SPARE_ID
from awgbot.agent.routing.model import (MIN_INTERVAL, PROBE_IDLE, PROBE_SECONDS, STANDBY_PROBE, Engine, Mark,
                                        NoBackupCode, PairHop, PeerName, SlotHealth, SpareRoute, Verdict)
from awgbot.agent.slots.model import Slot, SlotId
from awgbot.proto import events as ev
from awgbot.proto.types import IfName, Net4

log = logging.getLogger("awgbot.agent.reserve")

HANDSHAKE_MAX_S: Final = 180             # линк пары жив, пока рукопожатие не старше
_SPARES: Final = frozenset((RF_PEER_ID, RF_SPARE_ID))
_PEER_WHY: Final = frozenset(("off", "down", "no_gw", "rt_off", "peer"))

Note = tuple[str, dict[str, object]]     # событие к выпуску: имя каталога и поля


def engaged(e: Engine) -> bool:
    """РФ-доступ задействован: включён администратором и обвязка жива (слотов нет — не про обвязку)."""
    return bool(e.enabled and (e.working or e.why == "no_slots"))


def own_alive(h: SlotHealth | None) -> bool:
    """Свой слот жив: серия «стабильно жив», либо не падал и не недоступен (окно после переключения свежее и само по
    себе о мёртвом слоте не говорит — смотрим на отметку падения)."""
    if h is None:
        return False
    return bool(h.stable or (h.down_since is None and h.standing not in ("unavailable", "dead")))


class Taker:
    """Исполнение порта `routing.Spare` в сборке сервера и такт слота."""

    def __init__(self, store: Store, settings: Conf, session: Session, pair: Pair, routing: Routing, peers: Peers,
                 slots: Slots, *, emit: Callable[[str, dict[str, object]], None], clock: Clock,
                 monotonic: Callable[[], float], rnd: Callable[[], float] = random.random) -> None:
        self._store: Final = store
        self._settings: Final = settings
        self._session: Final = session
        self._pair: Final = pair
        self._routing: Final = routing
        self._peers: Final = peers
        self._slots: Final = slots
        self._emit: Final = emit
        self._clock: Final = clock
        self._monotonic: Final = monotonic
        self._rnd: Final = rnd
        self._lock: Final = threading.Lock()
        self._alive_at: float | None = None
        self._alive_ok = False
        self._last: dict[bool, Verdict] = {}
        self._next: dict[bool, float] = {}
        self._rx: int | None = None

    # ── условия слота ────────────────────────────────────────────────────────
    def _link_alive(self, link: IfName) -> bool:
        now = self._monotonic()
        with self._lock:
            if self._alive_at is not None and now - self._alive_at < ALIVE_CACHE_S:
                return self._alive_ok
        try:
            hs = self._peers.link_live(link).handshake
            age = (self._clock.now() - datetime.fromisoformat(hs)).total_seconds() if hs else None
            ok = age is not None and age <= HANDSHAKE_MAX_S
        except Exception:                                # noqa: BLE001 — не прочитан — линк не считается живым
            ok = False
        with self._lock:
            self._alive_at, self._alive_ok = now, ok
        return ok

    def has(self) -> bool:
        link = self._pair.link()
        if link is None or not self._slots.list():
            return False
        try:
            if not engaged(self._routing.engine()):
                return False
        except Exception:                                # noqa: BLE001
            return False
        st = self._session.peer_st()
        if st is None or st.rfp is None or not st.rfp.offer:
            return False
        return self._link_alive(link)

    # ── порт `routing.Spare` ─────────────────────────────────────────────────
    def slots(self) -> list[SpareRoute]:
        link = self._pair.link()
        return [SpareRoute(SlotId(RF_PEER_ID), link, None)] if link is not None and self.has() else []

    def verdict_clear(self) -> None:
        with self._lock:
            self._last.clear()
            self._next.clear()

    def verdict(self, slot: SlotId, active: bool) -> Verdict:
        link = self._pair.link()
        if link is None:
            return "down"
        now = self._monotonic()
        with self._lock:
            if active in self._last and now < self._next.get(active, 0.0):
                return self._last[active]
        verdict = self._routing.probe_via(link, None if active else Mark(1 << RF_PEER_ID), not active)
        every = (float(self._settings.get(PROBE_SECONDS)) * float(self._settings.get(PROBE_IDLE)) if active
                 else float(self._settings.get(STANDBY_PROBE)) * 60.0)
        with self._lock:
            self._last[active] = verdict
            self._next[active] = now + every * (1.0 - STANDBY_JITTER + 2.0 * STANDBY_JITTER * self._rnd()) \
                if every > 0 else 0.0
        return verdict

    def yields(self, active: SlotId | None, stable: list[SlotId]) -> bool:
        return active in _SPARES and any(s not in _SPARES for s in stable)

    def absent(self) -> tuple[NoBackupCode, PeerName] | None:
        if self._pair.link() is None or not self._slots.list():
            return None
        st = self._session.peer_st()
        rfp = st.rfp if st is not None else None
        if rfp is not None and rfp.offer:
            return None
        code: NoBackupCode = rfp.why if rfp is not None and rfp.why is not None else "wait"
        return code, PeerName(self._pair.peer_name())

    def pair(self) -> PairHop | None:
        """Правило линка пары — пока даю шлюзы (отметка согласия)."""
        link, peer4 = self._pair.link(), self._pair.peer4()
        if link is None or peer4 is None:
            return None
        try:
            offer = self._store.get().offer
        except Exception:                                # noqa: BLE001 — отметку не прочесть — шлюзов не даю
            return None
        return PairHop(link, peer4) if offer is not None and offer.on else None

    # ── разрешённые адреса линка пары ────────────────────────────────────────
    def allowed(self, wide: bool, quiet: bool = False) -> None:
        link, peer4 = self._pair.link(), self._pair.peer4()
        if link is None or peer4 is None:
            return
        nets = [Net4(f"{peer4}/32"), Net4("0.0.0.0/0")] if wide else [Net4(f"{peer4}/32")]
        try:
            self._peers.link_allowed_put(link, nets)
        except Exception as e:                           # noqa: BLE001 — повтор — страховкой такта
            log.warning("транзит: разрешённые адреса линка пары: %s", e)
            return
        if not quiet:
            log.info("транзит: разрешённые адреса линка пары — %s", ", ".join(nets))

    def _recreated(self) -> bool:
        """Линк пары пересоздан: счётчики устройства упали (новое устройство считает с нуля)."""
        link = self._pair.link()
        if link is None:
            return False
        try:
            rx = int(self._peers.link_live(link).rx)
        except Exception:                                # noqa: BLE001
            return False
        prev, self._rx = self._rx, rx
        return prev is not None and rx < prev

    # ── такт ─────────────────────────────────────────────────────────────────
    def sync(self, tick: int, reassert: bool) -> None:
        has = self.has()
        rec = self._store.get()
        had = rec.slot
        recreated = self._recreated() and has and had
        if has != had:
            if not has:
                self.allowed(False)                      # сначала узкие, потом файервол без входа «до established»
            self._store.put(replace(rec, slot=has))
            if not has:
                for kind, fields in self.gone(replace(rec, slot=has)):
                    self._emit(kind, fields)
            else:
                self.verdict_clear()                     # слот появился — прежний вердикт не в счёт
        elif recreated:
            log.info("транзит: линк пары «%s» пересоздан — разрешённые адреса заново", self._pair.peer_name())
        if has and (has != had or recreated or reassert):
            self.allowed(True, quiet=not (has != had or recreated))
        elif not has and reassert:
            self.allowed(False, quiet=True)              # страховка: сужение могло не пройти при пропаже слота
        self._use(has)

    def _use(self, has: bool) -> None:
        name = self._pair.peer_name()
        active = self._routing.active() if has else None
        using = active is not None and active.slot == RF_PEER_ID
        rec = self._store.get()
        if using and rec.use is None:
            since = self._clock.moment()
            self._store.put(replace(rec, use=since, lost=None))     # новый эпизод: прежняя пропажа не в счёт
            self._session.st_changed()
            log.warning("транзит: РФ-доступ через шлюзы «%s» — свои не отвечают", name)
            until = self._clock.after(int(self._settings.get(MIN_INTERVAL)) * 60)
            self._emit(ev.evt_reserveSwitch_rf_transit_on, {"peer": name, "since": since, "until": until})
        elif not using and rec.use is not None:
            self._store.put(replace(rec, use=None))
            self._session.st_changed()
            own = self._routing.active()
            slot = self._own(own.slot) if own.slot is not None and not own.spare else None
            if slot is not None and own_alive(self._health().get(slot.id)):
                log.info("транзит: свой слот %s ожил — РФ-доступ обратно", slot.id)
                self._emit(ev.evt_reserveSwitch_rf_transit_back, _back(name, slot))

    def _health(self) -> dict[int, SlotHealth]:
        return {int(h.slot): h for h in self._routing.slots()}

    def _own(self, slot: int) -> Slot | None:
        return next((s for s in self._slots.list() if int(s.id) == int(slot)), None)

    def gone(self, rec: Rec, why: LostWhy | None = None) -> list[Note]:
        """Слот пропал (отзыв согласия, обрыв линка пары, удаление пары): при несущем трафик — `routing.release`;
        ответ — что сказать (выпускает вызывающий: такт сразу, удаление пары — следующим тактом). РФ-доступ выключил
        сам администратор — сказать нечего."""
        if self._routing.active().slot != RF_PEER_ID:
            return []
        own = self._slots.list()
        if not own:
            return []
        health = self._health()
        alive = [s for s in own if own_alive(health.get(int(s.id)))]       # до перевода трафика
        try:
            self._routing.release(SlotId(RF_PEER_ID))
        except Exception as e:                           # noqa: BLE001
            log.warning("транзит: трафик со слота «%s» не переведён: %s", self._pair.peer_name(), e)
        rec = replace(rec, use=None)                      # эпизод кончился здесь: такт не объявит второй раз
        self._store.put(rec)
        self._session.st_changed()
        name = self._pair.peer_name()
        log.warning("транзит: слот «%s» пропал при несущем трафик", name)
        try:
            if not engaged(self._routing.engine()):
                return []
        except Exception:                                # noqa: BLE001 — не узнать — говорим
            pass
        if why is None:
            st = self._session.peer_st()
            code = st.rfp.why if st is not None and st.rfp is not None else None
            why = code if code in _PEER_WHY and code is not None else \
                ("unpaired" if self._pair.link() is None else "link")
        if alive:
            now = self._routing.active().slot
            first = next((s for s in alive if now is not None and int(s.id) == int(now)), None) or \
                next((s for s in alive if s.preferred), alive[0])
            return [(ev.evt_reserveSwitch_rf_transit_back, _back(name, first))]
        if rec.lost is not None and rec.lost.why == why:
            return []
        self._store.put(replace(rec, lost=Lost(self._clock.moment(), why)))
        return [(ev.evt_reserveSwitch_rf_transit_lost, {"peer": name, "reason": why})]


def _back(peer: str, slot: Slot) -> dict[str, object]:
    out: dict[str, object] = {"peer": peer, "gateway": {"id": int(slot.id), "name": str(slot.name)}}
    if slot.label:
        out["label"] = str(slot.label)
    return out


__all__ = ["HANDSHAKE_MAX_S", "Note", "Taker", "engaged", "own_alive"]
