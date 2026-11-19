"""rfpeer.py — РФ-доступ через второй сервер: исполнение `api.RfPeer` из двух сторон (`giver.py` — даю, `taker.py`
— беру) над одной отметкой `rsv_rfpeer`.

Такт, переключение тумблера и удаление пары идут под одним замком: удаление пары снимает отметку, и такт, начатый до
него, не запишет её заново уже без пары. Отказы чтений соседей в такте — строка журнала, такт идёт дальше.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Final

from awgbot.agent.firewall.api import FactsUnknown
from awgbot.agent.firewall.model import RfPeer as FwRfPeer
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.reserve.model import RF_VIA_MINE, ZONE_RF_CIDR
from awgbot.agent.reserve.res.model import Rf
from awgbot.agent.reserve.rfpeer.api import Pair
from awgbot.agent.reserve.rfpeer.giver import Giver
from awgbot.agent.reserve.rfpeer.model import REASSERT_TICKS, RF_PEER_ID, Offer, RfVia
from awgbot.agent.reserve.rfpeer.needs import FwSync, Routing, Slots
from awgbot.agent.reserve.rfpeer.record import Rec, RecordBroken, Store
from awgbot.agent.reserve.rfpeer.taker import Note, Taker
from awgbot.agent.routing.api import Spare
from awgbot.agent.wire.pair.st import StRfp
from awgbot.proto.types import Bytes, Moment

log = logging.getLogger("awgbot.agent.reserve")


class RfPeerBody:
    def __init__(self, store: Store, settings: Conf, events: Emitter, pair: Pair, routing: Routing, slots: Slots,
                 giver: Giver, taker: Taker, *, clock: Clock, fw_sync: FwSync | None) -> None:
        self._store: Final = store
        self._settings: Final = settings
        self._events: Final = events
        self._pair: Final = pair
        self._routing: Final = routing
        self._slots: Final = slots
        self._giver: Final = giver
        self._taker: Final = taker
        self._clock: Final = clock
        self._fw_sync: Final = fw_sync
        self._lock: Final = threading.RLock()
        self._ticks = 0
        self._pending: list[Note] = []

    def emit(self, kind: str, fields: dict[str, object]) -> None:
        self._events.emit(kind, "", fields)

    def _peek(self) -> Rec:
        """Отметка для чтений: не по форме — строка журнала и пустая (чтение не роняет экран и `st`)."""
        try:
            return self._store.get()
        except RecordBroken:
            log.error("РФ-доступ через второй сервер: отметка не по форме")
            return Rec()

    # ── даю ──────────────────────────────────────────────────────────────────
    def offer(self) -> Offer:
        return self._giver.offer()

    def rf_via(self) -> RfVia:
        return RfVia(self._giver.rule()[0], str(self._settings.get(ZONE_RF_CIDR)))

    def put(self, on: bool, now: bool = False) -> None:
        self._settings.put(RF_VIA_MINE, bool(on))
        if not now:
            return
        with self._lock:
            if self._pair.link() is None:
                return
            try:
                self._giver.sync()
            except Exception as e:                       # noqa: BLE001
                log.warning("РФ-доступ через второй сервер: согласие: %s", e)

    # ── такт ─────────────────────────────────────────────────────────────────
    def _section(self) -> FwRfPeer | None | str:
        try:
            return self.fw_section()
        except Exception:                                # noqa: BLE001 — не прочесть — «сменилось»
            return "?"

    def tick(self) -> None:
        n, self._ticks = self._ticks, self._ticks + 1
        reassert = n % REASSERT_TICKS == 0
        with self._lock:
            if self._pair.link() is None:
                # уход со слота при удалении пары — этим тактом, после самого удаления
                pending, self._pending = self._pending, []
                for kind, fields in pending:
                    self.emit(kind, fields)
                return
            before = self._section()
            for what, step in (("согласие", self._giver.sync), ("эпизод второй стороны",
                                                                 lambda: self._giver.episode(reassert)),
                               ("слот", lambda: self._taker.sync(n, reassert))):
                try:
                    step()
                except Exception as e:                   # noqa: BLE001 — такт идёт дальше
                    log.warning("РФ-доступ через второй сервер: %s: %s", what, e)
            changed = self._section() != before
        if changed and self._fw_sync is not None:
            try:
                self._fw_sync()
            except Exception as e:                       # noqa: BLE001 — таблица пересоберётся своим тактом
                log.warning("РФ-доступ через второй сервер: файервол не перерисован: %s", e)

    # ── порты и чтения ───────────────────────────────────────────────────────
    def spare(self) -> Spare:
        return self._taker

    def fw_section(self) -> FwRfPeer | None:
        if self._pair.link() is None:
            return None
        try:
            rec = self._store.get()
        except RecordBroken:
            raise FactsUnknown() from None
        offer4 = self._pair.peer4() if rec.offer is not None and rec.offer.on else None
        self4 = self._pair.self4() if rec.slot else None
        return FwRfPeer(offer4, self4) if offer4 is not None or self4 is not None else None

    def st_part(self) -> StRfp | None:
        if self._pair.link() is None:
            return None
        rec = self._peek()
        o = rec.offer
        return StRfp(bool(o is not None and o.on), o.why if o is not None else None, rec.use or "")

    def view(self) -> Rf:
        rec = self._peek() if self._pair.link() is not None else Rec()
        no_backup = None
        probe_down: Moment | None = None
        if self._pair.link() is not None and rec.use is None and self._slots.list():
            absent = self._taker.absent()
            if absent is not None:
                no_backup = absent[0]
            elif rec.slot:
                try:
                    h = next((h for h in self._routing.slots() if h.slot == RF_PEER_ID), None)
                except Exception:                        # noqa: BLE001 — не узнать — строки нет
                    h = None
                if h is not None and h.standing == "dead":
                    probe_down = h.down_since
        since, up, dn = self._giver.episode_view(rec.peer_use)
        return Rf(using_since=Moment(rec.use) if rec.use else None, no_backup=no_backup, probe_down_since=probe_down,
                  peer_since=Moment(since) if since else None, peer_up=Bytes(up), peer_down=Bytes(dn),
                  offer=bool(rec.offer is not None and rec.offer.on))

    def drop(self) -> None:
        with self._lock:
            rec = self._peek()
            if rec.slot:
                try:
                    self._pending = self._taker.gone(replace(rec, slot=False), "unpaired")
                except Exception as e:                   # noqa: BLE001
                    log.warning("транзит: уход со слота при удалении пары: %s", e)
            self._taker.allowed(False, quiet=True)
            self._store.drop()


__all__ = ["RfPeerBody"]
