"""giver.py — сторона, которая даёт: согласие пускать пользователей второго сервера через мои шлюзы и эпизод их
пользования (начало и конец событиями, объём — дельтами счётчиков транзита по поколению таблицы учёта).

Согласие — посчитанное правило: «Шлюзы для резерва» включено, свои шлюзы есть, РФ-доступ задействован и проходит,
активный слот — свой (не запасной) и доступен. Сам хожу через шлюзы второго сервера — не даю (петли нет). То же
правило решает, пускать ли гостевой экземпляр на этом сервере в мои шлюзы.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.reserve.model import RF_VIA_MINE
from awgbot.agent.reserve.rfpeer.api import Pair, Session, Transit
from awgbot.agent.reserve.rfpeer.model import Offer, OfferWhy
from awgbot.agent.reserve.rfpeer.needs import Routing, Slots
from awgbot.agent.reserve.rfpeer.record import Counters, Offered, PeerUse, Store
from awgbot.agent.reserve.rfpeer.taker import engaged
from awgbot.agent.traffic.model import delta
from awgbot.proto import events as ev
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")


class Giver:
    def __init__(self, store: Store, settings: Conf, session: Session, pair: Pair, routing: Routing, slots: Slots,
                 transit: Transit, *, emit: Callable[[str, dict[str, object]], None], clock: Clock) -> None:
        self._store: Final = store
        self._settings: Final = settings
        self._session: Final = session
        self._pair: Final = pair
        self._routing: Final = routing
        self._slots: Final = slots
        self._transit: Final = transit
        self._emit: Final = emit
        self._clock: Final = clock

    # ── согласие ─────────────────────────────────────────────────────────────
    def rule(self) -> tuple[bool, OfferWhy | None]:
        if not self._settings.get(RF_VIA_MINE):
            return False, "off"
        if not self._slots.list():
            return False, "no_gw"
        try:
            engine = self._routing.engine()
            if not engaged(engine):
                return False, "rt_off"
            active = self._routing.active()
            if active.slot is None or not engine.passing:
                return False, "down"
            if active.spare:
                return False, "peer"                     # сам хожу через чужие шлюзы — петли нет
            health = next((h for h in self._routing.slots() if h.slot == active.slot), None)
            if health is not None and health.standing in ("unavailable", "dead"):
                return False, "down"
        except Exception as e:                           # noqa: BLE001 — не посчиталось — не даю
            log.info("РФ-доступ через второй сервер: согласие не посчиталось: %s", e)
            return False, "down"
        return True, None

    def offer(self) -> Offer:
        on, why = self.rule()
        try:
            prev = self._store.get().offer
        except Exception:                                # noqa: BLE001 — отметку не прочесть — момента не знаю
            prev = None
        since = Moment(prev.since) if prev is not None and prev.on == on and prev.why == why else None
        return Offer(on, why, since)

    def sync(self) -> bool:
        """Согласие по смене: отметка с моментом, `st` заново. Ответ — сменилось ли."""
        on, why = self.rule()
        rec = self._store.get()
        prev = rec.offer
        if prev is not None and prev.on == on and prev.why == why:
            return False
        self._store.put(replace(rec, offer=Offered(on, why, self._clock.moment())))
        self._session.st_changed()                       # `st` второй стороне — по смене согласия
        if on:
            log.info("транзит: даю шлюзы «%s»", self._pair.peer_name())
        else:
            log.info("транзит: не даю шлюзы «%s»: %s", self._pair.peer_name(), why)
        return True

    # ── эпизод второй стороны ────────────────────────────────────────────────
    def counters(self) -> Counters:
        """Показания счётчиков транзита и поколение таблицы; таблицы нет или не прочитана — нули без поколения."""
        try:
            got = self._transit.rf_transit()
        except Exception:                                # noqa: BLE001
            got = None
        return Counters(0, 0, "") if got is None else Counters(int(got[0]), int(got[1]), str(got[2]))

    @staticmethod
    def volume(ep: PeerUse, now: Counters) -> tuple[int, int]:
        """Объём эпизода: накопленное и дельта от базы до `now` по поколению таблицы."""
        return (ep.acc_up + delta(ep.base.gen, now.gen, ep.base.up, now.up),
                ep.acc_dn + delta(ep.base.gen, now.gen, ep.base.dn, now.dn))

    def episode(self, advance: bool) -> None:
        """Вторая сторона ходит через мои шлюзы (`st.rfp.use`): начало — один раз на эпизод, конец — с объёмом.
        Эпизод узнаётся по моменту начала: другой момент при живой записи — конец прежнего и начало нового, а не один
        эпизод с суммой обоих. Объём копится дельтами (`advance` — страховочный такт): перезагрузка его не обнуляет."""
        st = self._session.peer_st()
        use_since = st.rfp.use if st is not None and st.rfp is not None else ""
        rec = self._store.get()
        ep = rec.peer_use
        name = self._pair.peer_name()
        if ep is not None and (not use_since or use_since != ep.since):
            up, dn = self.volume(ep, self.counters())
            rec = replace(rec, peer_use=None)
            self._store.put(rec)
            log.info("транзит: «%s» снова ходит своими шлюзами (через мои прошло ↑%d ↓%d)", name, up, dn)
            # нить — эпизод (момент его начала): «начал» следующего эпизода этим же тактом итог не вытесняет
            self._emit(ev.evt_reserveSwitch_rf_peer_done,
                       {"peer": name, "up": up, "down": dn, "since": ep.since or self._clock.moment()})
            ep = None
        if use_since and ep is None:
            self._store.put(replace(rec, peer_use=PeerUse(use_since, self.counters())))
            log.warning("транзит: «%s» ходит через мои шлюзы с %s", name, use_since)
            self._emit(ev.evt_reserveSwitch_rf_peer_in_use, {"peer": name, "since": use_since})
            return
        if use_since and ep is not None and advance:
            now = self.counters()
            up, dn = self.volume(ep, now)
            self._store.put(replace(rec, peer_use=PeerUse(ep.since, now, up, dn)))

    def episode_view(self, ep: PeerUse | None) -> tuple[str | None, int, int]:
        if ep is None:
            return None, 0, 0
        up, dn = self.volume(ep, self.counters())
        return ep.since, up, dn


__all__ = ["Giver"]
