"""alive.py — живость службы AWG: замер, скачок «упала — поднялась», простой и его тревога.

Замер — вопрос ядру о пирах основного интерфейса (`iface.show`): ответил — служба жива; служба хоста
ответила `failed` — интерфейса в ядре нет. Любой иной отказ (не на связи, занята, не уложилась, запрет,
неверный вызов, предел) — «не узнать», а не «AWG лежит»: замер не пишется. Пока переезд ждёт перезапуска процесса, прежний
основной интерфейс уже погашен, и замер по нему — ложная тревога: служба считается живой без замера.

Простой: начало — момент в состоянии (переживает перезапуск процесса), тревога — раз за простой, когда
он длится дольше порога настройки; «со звуком» управляет только звуком (выключен — та же тревога по
правилам тихих часов). Служба ожила — простой забыт.

Скачок такт видит против своего прошлого замера (память процесса; после старта — отметка в
состоянии): замер по кнопке пишет момент и итог, но скачка за такт не съедает.
"""
from __future__ import annotations

import logging
import threading
from typing import Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.needs import Window
from awgbot.agent.peers.lanes import Lanes
from awgbot.agent.peers.model import DOWN_ALERT_LOUD, DOWN_ALERT_MINUTES, Alive
from awgbot.agent.peers.store import Store
from awgbot.proto import events as ev
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.peers")

# «интерфейса в ядре нет» служба хоста говорит только `failed` (договор `iface.show`); прочие отказы —
# молчание, запрет, неверный вызов, предел, устаревший ответ — ничего об интерфейсе не говорят: не «AWG лежит»
DOWN: Final = "failed"


class Liveness:
    def __init__(self, *, store: Store, lanes: Lanes, host: Host, conf: Conf, clock: Clock, events: Emitter,
                 window: Bind[Window]) -> None:
        self._store: Final = store
        self._lanes: Final = lanes
        self._host: Final = host
        self._conf: Final = conf
        self._clock: Final = clock
        self._events: Final = events
        self._window: Final = window
        self._lock: Final = threading.Lock()
        self._seen: bool | None = None           # прошлый замер такта (память процесса)

    def measure(self) -> bool | None:
        """Отвечает ли основной интерфейс; `None` — служба хоста молчит (не узнать)."""
        name = self._lanes.main().name
        try:
            self._host.show(name)
            return True
        except HostRefused as e:
            if e.refusal.code != DOWN:
                log.warning("живость AWG: служба хоста не сказала об интерфейсе — замер пропущен: %s", e)
                return None
            return False

    def _now_ok(self) -> bool | None:
        if self._window.get().restart_pending():
            return True
        return self.measure()

    def alive(self) -> Alive:
        with self._store.snapshot():
            ok, at, since = self._store.server_ok(), self._store.alive_at(), self._store.down_since()
        return Alive(ok=ok, at=Moment(at) if at else None, down_since=Moment(since) if since else None)

    def refresh(self) -> Alive:
        if self._window.get().restart_pending():
            got = self.alive()
            return Alive(ok=True, at=got.at, down_since=got.down_since)
        ok = self.measure()
        if ok is not None:
            with self._store.tx():
                self._store.mark(ok, self._clock.moment())
        return self.alive()

    def mark(self) -> None:
        """Отметка без скачка и счёта простоя — шаг старта."""
        ok = self._now_ok()
        if ok is None:
            return
        with self._store.tx():
            self._store.mark(ok, self._clock.moment())
        with self._lock:
            self._seen = ok

    def tick(self) -> Moment | None:
        ok = self._now_ok()
        if ok is None:
            return None
        with self._lock:
            seen = self._seen
        with self._store.tx():
            prev = seen if seen is not None else self._store.server_ok()
            if prev is not None and prev != ok:
                # скачок — обычное событие той же транзакцией, что отметка
                self._events.emit(ev.evt_interface_service_up if ok else ev.evt_interface_service_down)
            self._store.mark(ok, self._clock.moment())
            self._downtime(ok)
        with self._lock:
            self._seen = ok
        return None

    def _downtime(self, ok: bool) -> None:
        if ok:
            self._store.down_clear()
            return
        since = self._store.down_since()
        if not since:
            self._store.down_since_put(self._clock.moment())
            return
        minutes = max(0, int(self._conf.get(DOWN_ALERT_MINUTES)))
        try:
            down = (self._clock.now() - self._clock.parse(since)).total_seconds()
        except ValueError:
            self._store.down_since_put(self._clock.moment())   # начало не читается — простой с этого замера
            return
        if down < 0:                                           # часы перевели назад — простой с этого замера
            self._store.down_since_put(self._clock.moment())
            return
        if down >= minutes * 60 and not self._store.down_told():
            self._store.down_told_put()
            # письмо — сразу; выключенный звук — та же тревога по правилам тихих часов
            if bool(self._conf.get(DOWN_ALERT_LOUD)):
                self._events.emit(ev.evt_interface_service_stayed_down, "loud", {"minutes": minutes})
            else:
                self._events.emit(ev.evt_interface_service_stayed_down, "calm", {"minutes": minutes})

    def restart(self) -> None:
        self._host.restart(self._lanes.main().name)


__all__ = ["DOWN", "Liveness"]
