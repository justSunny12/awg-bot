"""watch.py — наблюдатель резерва: счётчик приёма линка к резерву, пропуски keepalive и проба `ping` по гостевому
каналу по подозрению (`wire/live`); линк к резерву со слов хоста один раз на такт; строка `rsv` снимка, линк для
панели, проверка группы `rsv` монитора.

Состояние линка (`link.gw_rsv_state`) и счётчики (`link.gw_rsv_transfer`) такт читает в начале и держит до следующего:
панель, снимок и проверка монитора читают память, а не хост. «Резерв не отвечает» и «снова на связи» — отметки хода
(`progress.down_at`, `up_at`): их запись — повод снимку серверу.
"""
from __future__ import annotations

import threading
from typing import Final

from awgbot.agent.gw.mon.model import Check, Note
from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.model import PROBE_S, SUSPECT_S, RsvLink, Seen
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.snapshot import RsvSnap
from awgbot.agent.wire.live import liveness
from awgbot.core.link.model import RsvState, Transfer
from awgbot.proto.types import Bytes, Moment


class Watch:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._lock: Final = threading.Lock()
        self._lv = liveness.Liveness()
        self._down_since: Moment | None = None
        self._rsv: RsvState | None = None
        self._rsv_read = False
        self._transfer: Transfer | None = None

    # ── линк к резерву со слов хоста ─────────────────────────────────────────
    def refresh(self) -> None:
        """Начало такта: состояние линка и счётчики — свежие («не узнать» — `None`, не «линка нет»)."""
        try:
            rsv: RsvState | None = self._c.host.rsv_state()
        except HostRefused as e:
            log.info("reserve: состояние линка к резерву не прочитано: %s", e)
            rsv = None
        try:
            tr: Transfer | None = self._c.host.rsv_transfer()
        except HostRefused:
            tr = None
        with self._lock:
            self._rsv, self._rsv_read, self._transfer = rsv, True, tr

    def rsv(self) -> RsvState | None:
        with self._lock:
            read = self._rsv_read
        if not read:
            self.refresh()
        with self._lock:
            return self._rsv

    def present(self) -> bool | None:
        """Конфиг линка к резерву на хосте; `None` — не узнать."""
        rsv = self.rsv()
        return None if rsv is None else rsv.conf

    def is_open(self) -> bool:
        """Открыта ли пересылка по последнему чтению (панель, снимок); не узнать — «закрыта». Решение о пересылке
        при «не узнать» не принимается вовсе — оно читает `rsv()` само."""
        rsv = self.rsv()
        return bool(rsv is not None and rsv.open)

    def opened(self, is_open: bool) -> None:
        """Пересылка открыта или закрыта исполнителем — память до следующего чтения."""
        with self._lock:
            if self._rsv is not None:
                r = self._rsv
                self._rsv = RsvState(conf=r.conf, up=r.up, open=is_open, sources=r.sources if is_open else (), tg=r.tg)

    def forget(self) -> None:
        """Раздел снят: память линка — прочь."""
        with self._lock:
            self._rsv, self._rsv_read, self._transfer = None, False, None
            self._lv = liveness.Liveness()
            self._down_since = None

    def counters(self) -> tuple[int, int] | None:
        with self._lock:
            tr = self._transfer
        return (int(tr.rx), int(tr.tx)) if tr is not None and tr.present else None

    # ── живость ──────────────────────────────────────────────────────────────
    def tick(self, now: float) -> None:
        c = self.counters()
        act = liveness.step(self._lv, now, c[0] if c else None,
                            suspect_s=int(self._c.conf.get(SUSPECT_S)), probe_s=int(self._c.conf.get(PROBE_S)))
        if act == "ping":
            self._p.guest.send("ping", {"n": self._lv.nonce})
        elif act == "down":
            at = self._c.moment()
            with self._lock:
                self._down_since = at
            self._mark(down=at)
            log.warning("reserve: резерв не отвечает по линку")
        elif act == "up":
            with self._lock:
                self._down_since = None
            self._mark(up=self._c.moment())
            log.info("reserve: резерв снова на связи")

    def _mark(self, *, down: str = "", up: str = "") -> None:
        """Отметка хода — снимок серверу (коммит будит такт снимка)."""
        try:
            with self._c.store.tx():
                if self._c.store.section() is None:
                    return
                pr = self._c.store.progress()
                if down:
                    pr.down_at = down
                if up:
                    pr.up_at = up
                self._c.store.progress_put(pr)
        except Exception as e:                            # noqa: BLE001 — запись отметки такт не роняет
            log.info("reserve: отметка связи с резервом не записана: %s", e)

    def word(self) -> None:
        liveness.word(self._lv, self._c.mono())

    def pong(self, nonce: str) -> None:
        liveness.pong(self._lv, self._c.mono(), nonce)

    def seen(self) -> tuple[Seen, Moment | None]:
        """Связь с резервом: ok | suspect | down | absent (линка нет) и с какого момента не отвечает."""
        if self.present() is False:
            return "absent", None
        st = self._lv.state
        with self._lock:
            since = self._down_since
        return st, since if st == "down" else None

    def reset_live(self) -> None:
        """Память живости — заново (такт без раздела)."""
        self._lv = liveness.Liveness()

    # ── что видно наружу ─────────────────────────────────────────────────────
    def link(self) -> RsvLink | None:
        sec = self._c.store.section()
        if sec is None:
            return None
        pr = self._c.store.progress()
        seen, since = self.seen()
        c = self.counters() or (0, 0)
        open_since = Moment(pr.open_at) if pr.open_at else None
        return RsvLink(name=sec.name[:64], peer_name=sec.peer_name[:64], seen=seen, since=since, open=self.is_open(),
                       open_since=open_since, rx=Bytes(c[0]), tx=Bytes(c[1]), pending=bool(pr.link_pending))

    def snapshot(self) -> RsvSnap | None:
        """Поле `rsv` снимка: связь с резервом, пересылка, слово резерва. Чей шлюз основы и долю шлюз не называет."""
        if self._c.store.section() is None:
            return None
        seen, since = self.seen()
        return RsvSnap(seen=seen, since=str(since or ""), gen=0, open=self.is_open(),
                       state=self._c.store.progress().reserve_state[:16], primary="")

    def check(self) -> tuple[Check, ...]:
        """Проверка группы `rsv`: резервный линк на связи (имя — второго сервера из раздела) либо молчит с момента."""
        sec = self._c.store.section()
        if sec is None:
            return ()
        seen, since = self.seen()
        down = seen in ("down", "absent")
        name = sec.reserve_name()
        names = (name,) if name else ()
        note = Note("silent", names=names, since=since) if down else Note("online", names=names)
        return (Check("rsv_link", not down, group="rsv", note=note),)


__all__ = ["Watch"]
