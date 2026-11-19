"""liveness.py — такт `reserve.liveness`: живость второго сервера по приёму на линке пары, живость своих шлюзов к
зоне второго сервера по их снимкам, `st` по смене, такт гостевого канала.

Живость — машина `wire/live` над счётчиком приёма линка пары (`peers.link_live`): keepalive второй стороны идёт в
25–35 с, тишина ≥ `reserve.suspect_seconds` (не ниже планки keepalive + такт) — проба `ping` по каналу; ответа нет
`reserve.probe_seconds` — «нет связи» (`tick:liveness{down}`, событие переходом) и нынешняя сессия закрывается: TCP
полуоткрыт и сам этого не заметит. Признак жизни после «нет связи» — `tick:liveness{up}`, `st` заново, клиент
переподключается сразу. Непрочитанный счётчик — «не узнать»: ни подозрения, ни «нет связи». Память машины — в
процессе: после перезапуска посреди «нет связи» (отметка в строке) машина начинает с «нет связи», первый
прочитанный счётчик — база, а не жизнь: второго «нет связи» и ложного «снова на связи» нет.

Шлюзы своей линии, которые дольше `GW_DOWN_S` не видят зону второго сервера (снимок: `rsv.seen = down`, или `absent`
у шлюза на связи), — `tick:gw_links` раз в `GW_TICK_S`; отметка, однажды поставленная, держится, пока шлюз не видит.
"""
from __future__ import annotations

import threading
from typing import Callable, Final

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import SessionView
from awgbot.agent.reserve.session._ctx import Ctx, log
from awgbot.agent.reserve.session.model import GW_DOWN_S, GwLinks, Liveness as LiveBody
from awgbot.agent.wire.live import liveness as live
from awgbot.agent.wire.pair.words import Ping
from awgbot.proto.types import IfName

GW_TICK_S: Final = 60                    # такт шлюзов своей линии к зоне второго сервера


class Live:
    """Память живости линка пары (машина `wire/live`), общая для такта и потока сессии."""

    def __init__(self, mono: Callable[[], float]) -> None:
        self._mono = mono
        self._lock = threading.Lock()
        self._lv: live.Liveness | None = None
        self.base = False

    def get(self, restored_down: Callable[[], bool]) -> live.Liveness:
        with self._lock:
            if self._lv is None:
                self._lv = live.Liveness()
                if restored_down():
                    self._lv.state, self.base = "down", True
            return self._lv

    def word(self) -> None:
        with self._lock:
            lv = self._lv
        if lv is not None:
            live.word(lv, self._mono())

    def pong(self, nonce: str) -> None:
        with self._lock:
            lv = self._lv
        if lv is not None:
            live.pong(lv, self._mono(), nonce)

    def down(self) -> bool:
        with self._lock:
            return self._lv is not None and self._lv.state == "down"

    def reset(self) -> None:
        with self._lock:
            self._lv, self.base = None, False


class Ticker:
    def __init__(self, c: Ctx, mem: Live, *, ping: Callable[[str], bool], drop: Callable[[], None],
                 wake: Callable[[], None], st_changed: Callable[[], None], st_tick: Callable[[], None],
                 guest_tick: Callable[[], None], unpaired: Callable[[], None]) -> None:
        self._c = c
        self._mem = mem
        self._ping, self._drop, self._wake = ping, drop, wake
        self._st_changed, self._st_tick, self._guest_tick, self._unpaired = st_changed, st_tick, guest_tick, unpaired
        self._gw_due = 0.0

    def tick(self) -> None:
        c = self._c
        try:
            peer = c.store.peer()
        except Exception as e:                            # noqa: BLE001 — не узнать: такт пропускается
            log.info("канал пары: строка пары не прочиталась: %s", e)
            return
        if peer is None:
            self._mem.reset()
            self._unpaired()
            self._guest_tick()
            return
        self._step(peer.link)
        self._st_tick()
        if c.mono() >= self._gw_due:
            self._gw_due = c.mono() + GW_TICK_S
            self._gw_links()
        self._guest_tick()

    # ── линк пары ────────────────────────────────────────────────────────────
    def _restored_down(self) -> bool:
        try:
            return self._c.engine.view(SessionView).down_since is not None
        except Exception:                                 # noqa: BLE001 — строка не прочиталась: с «на связи»
            return False

    def _rx(self, link: IfName) -> int | None:
        try:
            return int(self._c.peers.link_live(link).rx)
        except Exception:                                 # noqa: BLE001 — не узнать ≠ тишина
            return None

    def _step(self, link: IfName) -> None:
        lv = self._mem.get(self._restored_down)
        rx = self._rx(link)
        if self._mem.base and not lv.pending_up:
            if rx is not None:
                lv.last_rx, self._mem.base = rx, False
            return
        self._mem.base = False
        step = live.step(lv, self._c.mono(), rx, suspect_s=self._c.suspect_s(), probe_s=self._c.probe_s())
        if step == "ping":
            self._ping(lv.nonce)
        elif step == "down":
            log.warning("канал пары: второй сервер не отвечает — линк пары молчит")
            self._own(LiveBody(step="down"))
            self._drop()
        elif step == "up":
            log.info("канал пары: второй сервер снова на связи")
            self._st_changed()
            self._own(LiveBody(step="up"))
            self._wake()

    def _own(self, body: LiveBody) -> None:
        try:
            self._c.engine.send("session", Event("tick:liveness", body))
        except Exception as e:                            # noqa: BLE001 — переход не лёг: следующий шаг машины
            log.warning("канал пары: такт живости не записан: %s", e)

    # ── свои шлюзы к зоне второго сервера ────────────────────────────────────
    def _gw_links(self) -> None:
        c = self._c
        try:
            marked = set(c.own_data().gw_down)
            now = c.clock.now()
            down: list[int] = []
            usable = 0
            for slot in c.slots.list():
                if not slot.usable:
                    continue
                usable += 1
                snap = c.slots.snapshot(slot.id)
                rsv = snap.rsv if snap is not None else None
                if rsv is None:
                    continue
                lost = rsv.seen == "down" or (rsv.seen == "absent" and c.slots.channel_alive(slot.id))
                if not lost:
                    continue
                long = False
                if rsv.since:
                    try:
                        long = (now - c.clock.parse(rsv.since)).total_seconds() >= GW_DOWN_S
                    except ValueError:
                        long = False
                if long or int(slot.id) in marked:
                    down.append(int(slot.id))
        except Exception as e:                            # noqa: BLE001 — снимки не прочитались: отметки прежние
            log.info("канал пары: снимки шлюзов не прочитались: %s", e)
            return
        body = GwLinks(down=tuple(sorted(down)), all_down=usable > 0 and len(down) == usable)
        try:
            c.engine.send("session", Event("tick:gw_links", body))
        except Exception as e:                            # noqa: BLE001 — переход не лёг: следующий такт
            log.warning("канал пары: такт шлюзов не записан: %s", e)


def ping_word(nonce: str) -> Ping:
    return Ping(n=nonce)


__all__ = ["GW_TICK_S", "Live", "Ticker", "ping_word"]
