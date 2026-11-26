"""quorum.py — объект протокола `Quorum` у сервера: один объект над готовыми сторонами.

`ServerQuorum` сам ничего не решает: порты слотов, пауза, слова, такты, долгая задача и чтения расходятся по сторонам
(лидер, ключи, зонды, сокеты; кандидат линии второй стороны с её ключами и хозяином гостя; кандидат своей линии в
отъезде) и телам общей части (взгляды шлюзов, раздел, пауза, карточки); слова канала пары и своих шлюзов — по
таблице `routes.Routes`, слова гостевого канала — стороне кандидата её линии напрямую. Стороны сериализуют себя
сами: общего замка здесь нет, замков их входов объект не берёт. Своя память одна — отметка сессии канала пары
(открыта ли и с какого момента): по ней такт замечает сессию, открытую заново, и велит сторонам сказать свои слова
ещё раз. Отметка лежит под малым замком, под которым соседей нет.

Строки журнала — кодами: `gw_port_failed` (вход порта слотов, слот, сбой), `gwword_kind` и `gwword_form` (слово шлюза
вне словаря либо не по форме), `guestword_unrouted` (слово гостевого канала не взял никто: слот и вид), `tick_failed`
(шаг такта, сбой), `probe_apply_failed`, `probe_voters_failed`. Слов, точек и параметров зондов в строках нет; о сбое
— код отказа либо имя типа.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.quorum.model import Off
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import SessionView
from awgbot.agent.reserve.quorum.cand_card import PeerCard
from awgbot.agent.reserve.quorum.cand_host import CandHost
from awgbot.agent.reserve.quorum.cand_keys import PeerKeysSide
from awgbot.agent.reserve.quorum.cand_side import CandSide
from awgbot.agent.reserve.quorum.card import Card
from awgbot.agent.reserve.quorum.gw_views import GwViews
from awgbot.agent.reserve.quorum.lead_side import LeadSide
from awgbot.agent.reserve.quorum.model import QKeysAct, QKeysInfo, QuoSection
from awgbot.agent.reserve.quorum.pause import Pause
from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.reserve.quorum.probe_side import ProbeSide
from awgbot.agent.reserve.quorum.qback_side import QBackSide
from awgbot.agent.reserve.quorum.qk_side import QkSide
from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.reserve.quorum.section import QuoSections
from awgbot.agent.reserve.quorum.sock_build import Socks
from awgbot.agent.reserve.res.model import QuorumMine, QuorumPeer, Seen
from awgbot.agent.slots.model import SlotId, Version
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QShare, QTakeNo, QTakeOk, QuorumWireError, QView, QWord
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")

Words = Sequence[tuple[Kind, Mapping[str, Json]]]


class ServerQuorum:
    def __init__(self, engine: Engine, lead: LeadSide, qk: QkSide, probes: ProbeSide, socks: Socks, gw: GwViews,
                 sections: QuoSections, pause: Pause, card: Card, routes: Routes, *, cand: CandSide,
                 pkeys: PeerKeysSide, host: CandHost, qback: QBackSide, peer_card: PeerCard) -> None:
        self._engine: Final = engine
        self._lead: Final = lead
        self._qk: Final = qk
        self._probes: Final = probes
        self._socks: Final = socks
        self._gw: Final = gw
        self._sections: Final = sections
        self._pause: Final = pause
        self._card: Final = card
        self._routes: Final = routes
        self._cand: Final = cand
        self._pkeys: Final = pkeys
        self._host: Final = host
        self._qback: Final = qback
        self._peer_card: Final = peer_card
        self._lock: Final = threading.Lock()             # только отметка сессии: соседей под замком нет
        self._seen: tuple[bool, Moment | None] | None = None    # сессия прошлым тактом; `None` — тактов не было

    # ── порты слотов: исключений наружу нет ──────────────────────────────────
    def _port_failed(self, port: str, slot: object, e: BaseException) -> None:
        log.warning("%s port=%s slot=%s err=%s", "gw_port_failed", port, slot, err(e))

    def sections(self, slot: SlotId) -> QuoSection | None:
        try:
            return self._sections.of(slot)
        except Exception as e:                           # noqa: BLE001 — раздела не узнать: шлюз держит прежний
            self._port_failed("sections", slot, e)
            return None

    def gw_opened(self, slot: SlotId, version: Version) -> Words:
        # отметка шлюза и слово о паузе друг от друга не зависят: остаток паузы шлюзу больше никто не скажет.
        # Сторон кандидата отсюда не звать: вход идёт под замком очереди сессий слота службы слотов
        try:
            self._gw.opened(int(slot))
        except Exception as e:                           # noqa: BLE001 — сессию шлюза сбой кворума не рвёт
            self._port_failed("gw_opened", slot, e)
        try:
            return self._pause.opened()
        except Exception as e:                           # noqa: BLE001
            self._port_failed("gw_opened", slot, e)
            return ()

    def gw_word(self, slot: SlotId, msg: Message) -> Words:
        try:
            kind = str(msg.kind)
            try:
                word = words.decode(kind, msg.body, lax=True)
            except KeyError:
                log.warning("%s slot=%s kind=%s", "gwword_kind", slot, kind)
                return ()
            except QuorumWireError as e:
                log.warning("%s slot=%s kind=%s code=%s field=%s", "gwword_form", slot, kind, e.code, e.field)
                return ()
            self._routes.gw(int(slot), word)
        except Exception as e:                           # noqa: BLE001 — сессию шлюза сбой обработчика не рвёт
            self._port_failed("gw_word", slot, e)
        return ()

    def snapshot_in(self, slot: SlotId, snap: Snapshot) -> None:
        # подтверждение держателя и взгляд шлюза друг от друга не зависят: сбой одного второму не помеха
        steps: tuple[tuple[str, Callable[[], object]], ...] = (
            ("snapshot_in.qk", lambda: self._qk.gw_snap(int(slot), snap.quo)),
            ("snapshot_in.gw", lambda: self._gw.snap(int(slot), snap.quo)))
        for name, step in steps:
            try:
                step()
            except Exception as e:                       # noqa: BLE001
                self._port_failed(name, slot, e)

    def gw_closed(self, slot: SlotId) -> None:
        try:
            self._gw.closed(int(slot))
        except Exception as e:                           # noqa: BLE001
            self._port_failed("gw_closed", slot, e)

    # ── пауза ────────────────────────────────────────────────────────────────
    def pause(self, seconds: int) -> None:
        self._pause.pause(seconds)

    def pause_cancel(self) -> None:
        self._pause.cancel()

    # ── слова ────────────────────────────────────────────────────────────────
    def word_in(self, word: QWord) -> None:
        # исключение обработчика — вызывающему: сессия пишет строку и остаётся открытой
        self._routes.pair(word)

    def ask_no(self, word: AskNo) -> None:
        self._cand.ask_no(word)

    def guest_word_in(self, slot: int, word: QWord) -> None:
        # исключение стороны — вызывающему: гостевой канал пишет строку и сессию шлюза держит
        if isinstance(word, QView | QTakeOk | QTakeNo | QShare) and self._cand.guest_word(int(slot), word):
            return
        log.warning("%s slot=%s kind=%s", "guestword_unrouted", slot,
                    getattr(type(word), "KIND", type(word).__name__))

    def guest_qcount(self, y: int, v: int, t: int) -> None:
        self._host.qcount(y, v, t)

    def guest_hello(self) -> None:
        self._host.hello()

    # ── такты, задача, исполнитель ───────────────────────────────────────────
    def tick(self) -> None:
        steps: tuple[tuple[str, Callable[[], None]], ...] = (
            ("lead", self._lead.tick), ("session", self._session_step), ("keys", self._qk.tick),
            ("probes", self._probes.tick), ("cand", self._cand.tick), ("host", self._host.tick),
            ("qback", self._qback.tick))
        for name, step in steps:
            try:
                step()
            except Exception as e:                       # noqa: BLE001 — сбой шага остальные шаги не отменяет
                log.warning("%s step=%s err=%s", "tick_failed", name, err(e))

    def _session_step(self) -> None:
        """Сессия канала пары открылась заново — стороны говорят свои слова ещё раз (вторая сторона могла их
        потерять вместе с прежней сессией). Сторон кандидата шаг не касается: свои слова они повторяют сами."""
        v = self._engine.view(SessionView)
        with self._lock:
            last = self._seen
        failed: Exception | None = None
        if v.up and (last is None or not last[0] or last[1] != v.since):
            for renew in (self._qk.session_new, self._probes.session_new):
                try:
                    renew()
                except Exception as e:                   # noqa: BLE001 — вторая сторона узнаёт всё равно
                    failed = failed or e
        with self._lock:
            self._seen = (v.up, v.since)
        if failed is not None:
            raise failed

    def probe_tick(self) -> None:
        try:
            want = self._probes.apply()
        except Exception as e:                           # noqa: BLE001 — желаемого не узнать: голосующие как стояли
            log.warning("%s err=%s", "probe_apply_failed", err(e))
            return
        try:
            self._socks.voters.probe_tick(want)
        except Exception as e:                           # noqa: BLE001 — такт не роняет планировщик
            log.warning("%s err=%s", "probe_voters_failed", err(e))

    def run(self, stop: threading.Event) -> None:
        self._socks.task.run(stop)

    def execute(self, op: QKeysAct, key: str) -> Event:
        return self._qk.execute(op, key)

    def unpaired(self, cur: sqlite3.Cursor) -> None:
        # замков входов нет: такт в это время может ждать замка записи базы, который держит вызывающий.
        # Записи сторон ложатся в транзакцию вызывающего по его соединению — курсор им не нужен. Записи — первыми:
        # отказ записи откатит транзакцию вызывающего, и память до него не тронута
        self._qk.unpaired()
        self._probes.unpaired()
        self._pkeys.unpaired()
        self._gw.forget()
        self._pause.forget()
        self._card.forget()
        self._cand.unpaired()
        self._host.forget()
        self._qback.unpaired()
        with self._lock:
            self._seen = None

    # ── чтения ───────────────────────────────────────────────────────────────
    def st_part(self) -> StQuo | None:
        return self._lead.st_part()

    def off(self) -> tuple[Off, ...]:
        return self._lead.off()

    def pending(self) -> bool:
        return self._lead.pending()

    def keys(self) -> QKeysInfo | None:
        return self._qk.info()

    def mine(self) -> QuorumMine | None:
        return self._card.mine()

    def peer(self) -> QuorumPeer | None:
        return self._peer_card.peer()

    def back_seen(self) -> Seen | None:
        return self._qback.seen()

    def guest_count(self) -> tuple[int, int, int] | None:
        return self._host.count()


__all__ = ["ServerQuorum"]
