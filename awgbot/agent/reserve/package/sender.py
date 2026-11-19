"""sender.py — основа: отметки «пора собрать», отправка частями, ответы второй стороны, исполнитель `PkgBuild`.

Отметки — в памяти процесса: правка, которой журнал не везёт (`mark`, коммит данных без захвата журнала), —
следующий пакет не раньше `BATCH_S` с последней правки (пачка правок — одним пакетом); плановый — по сроку
`reserve.pkg_minutes` ± 40 % (сетевой такт с джиттером), только если содержимое сменилось; при журнале — ещё плановый
снимок (событий после подтверждённого снимка больше `SNAP_EVENTS` либо сутки ± 40 %, если события были). Пакет в
пути (собран, без ответа) — следующий не собирается; без ответа дольше `SENDING_STALE_S` — отправка несостоявшаяся.
Отвергнутый (`pkg_bad`, обрыв сессии на отправке) — повтор с отступом от `BATCH_S` удвоением до `RETRY_MAX_S`;
отступ снимают подтверждение, новая сессия и `st` второй стороны, где её зона больше не занята. `st` второй стороны,
называющее не подтверждённый пакет (или никакой), — отметка заново, один раз на `st`. Подтверждение снимает отметку
правки, если правка была до сборки; поздняя правка уходит следующим пакетом; любое `pkg_ok` снимает отправку в пути и
отступ (ответ пришёл), подтверждением считается только своё. Просьба журнала о снимке со сбросом держится до
подтверждения снимка, собранного после неё. Подтверждение пакета без журнала оставляет снимки слияния его поколения и
прежнего подтверждённого, снимка журнала — ни одного.
"""
from __future__ import annotations

import dataclasses
import logging
import threading
from typing import Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import DATA, KERNEL, Commit, Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import BackView, OutView, PairView, SessionView
from awgbot.agent.reserve.journal.model import SNAP_DAY_S, SNAP_EVENTS, SnapAck
from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.model import PKG_MIN
from awgbot.agent.reserve.package import records
from awgbot.agent.reserve.package.api import Session
from awgbot.agent.reserve.package.disk import Bases
from awgbot.agent.reserve.package.make import Maker
from awgbot.agent.reserve.package.model import (BATCH_S, DONE, PKG_BAD, PKG_OK, RETRY_MAX_S, SENDING_STALE_S,
                                                TIMER_JITTER, PkgAck, PkgBadBody, PkgBuild, PkgBuilt, PkgFailed,
                                                PkgGone, PkgTrouble, RecvFault)
from awgbot.agent.reserve.package.ports import Mono, Rnd
from awgbot.agent.reserve.package.records import Act, Sent
from awgbot.agent.reserve.res.model import PkgFault
from awgbot.agent.wire.pair.words import Pkg, PkgBad, PkgOk, chunks
from awgbot.common.backoff import jitter
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve.package")

OWNER: Final = "reserve"
HOME_BACK: Final = ("idle", "relaying", "forced")       # возврат не идёт: пользователи на своём сервере
HOSTING: Final = ("taking", "serving", "releasing")     # `st.in` второй стороны: у неё пользователи этого сервера
_FAULTS: Final[Mapping[str, PkgFault]] = {"parts": "parts", "size": "size", "print": "print", "format": "format",
                                           "store": "store", "seal": "seal", "other": "other"}


def _fault_of(peer: str) -> PkgFault:
    """Код экрана по коду отказа второй стороны (`busy` и прочее — `other`)."""
    return _FAULTS.get(peer, "other")


class Sender:
    def __init__(self, *, maker: Maker, kernel: Kernel, engine: Engine, session: Session, journal: JournalStore,
                 conf: Conf, state: State, clock: Clock, mono: Mono, rnd: Rnd, bases: Bases) -> None:
        self._maker: Final = maker
        self._kernel: Final = kernel
        self._engine: Final = engine
        self._session: Final = session
        self._journal: Final = journal
        self._conf: Final = conf
        self._state: Final = state
        self._clock: Final = clock
        self._mono: Final = mono
        self._rnd: Final = rnd
        self._bases: Final = bases
        self._lock: Final = threading.RLock()
        self._due_at: float | None = None             # последняя правка вне журнала
        self._built_mono: float | None = None         # когда собран пакет в пути: правки после — не в нём
        self._force_next = False                      # `due` сказал «по отметке правки»: собрать и без смены
        self._sending: tuple[int, float] | None = None
        self._blob: bytes | None = None
        self._built: PkgBuilt | None = None
        self._bad_n = 0
        self._retry_at: float | None = None
        self._bad_why: RecvFault | None = None
        self._bad_since: Moment | None = None
        self._trouble: PkgTrouble | None = None
        self._reset_at: float | None = None           # журнал просил снимок со сбросом
        self._st_at: str | None = None                # `st` второй стороны, по которому уже решали
        self._session_since: str | None = None        # начало сессии, которую уже видели (до первой — нет)
        # захват журнала: правку базы везёт журнал, не пакет (заново — каждым `due`)
        self._capture = maker.capture()
        # плановый срок взводится сборкой: первый плановый пакет — через срок от старта процесса
        self._timer_at = mono() + self._timer_delay()

    # ── отметки ──────────────────────────────────────────────────────────────
    def mark(self) -> None:
        self._due_at = self._mono()

    def snap_need(self, reset: bool) -> None:
        now = self._mono()
        self._due_at = now
        if reset:
            self._reset_at = now

    def reset_asked(self) -> bool:
        return self._reset_at is not None

    def in_flight(self) -> int | None:
        """Снимок журнала собирается или собран и ждёт ответа; без замка подпакета: журнал не ждёт сборки."""
        building = self._maker.snapping
        if building is not None:
            return building
        sending, built = self._sending, self._built
        if sending is None or built is None or built.jrn is None or built.gen != sending[0]:
            return None
        return built.gen if self._mono() - sending[1] <= SENDING_STALE_S else None

    def committed(self, commit: Commit) -> None:
        """Подписчик коммита ядра: коммит данных без захвата журнала — отметка правки. Счётчики, откат и записи
        самого резерва и ядра (строки автоматов, свои ключи) — не повод."""
        if commit.kind != DATA or self._capture:
            return
        if commit.owners and commit.owners <= {OWNER, KERNEL}:
            return
        self._due_at = self._mono()

    def _timer_delay(self) -> float:
        return jitter(max(1, int(self._conf.get(PKG_MIN))) * 60, TIMER_JITTER, self._rnd)

    def _timer_due(self) -> bool:
        now = self._mono()
        if now >= self._timer_at:
            self._timer_at = now + self._timer_delay()
            return True
        return False

    def _snap_due(self, sent: Sent) -> bool:
        ok = sent.ok.marks if sent.ok else None
        snap_i = ok.i if ok is not None else 0
        last = self._journal.last_i()
        if last - snap_i > SNAP_EVENTS:
            return True
        if not sent.snap_next or last <= snap_i:
            return False
        return self._clock.passed(sent.snap_next)

    def _retry_clear(self) -> None:
        self._bad_n, self._retry_at, self._bad_why, self._bad_since = 0, None, None, None

    def _st_seen(self, sv: SessionView, home: bool, sent: Sent) -> None:
        """Реакции на новую сессию и новое `st` второй стороны — один раз на каждое."""
        since = str(sv.since or "")
        if since != self._session_since:
            if self._session_since is not None:
                self._retry_clear()                       # отступ отвергнутого — от прежней сессии
            self._session_since = since
        at = str(sv.peer_st_at or "")
        peer = sv.peer_st
        if peer is None or at == self._st_at:
            return
        self._st_at = at
        if self._bad_why == "busy" and peer.inn not in HOSTING:
            self._retry_clear()                           # «зона занята» прошла — пакет без отступа
        if home and sent.ok and peer.pkg.fp != sent.ok.fp and self._due_at is None:
            log.info("резерв: у второй стороны пакет %s вместо %s — отправлю заново", peer.pkg.fp[:8] or "—",
                     sent.ok.fp[:8])
            self.mark()

    def due(self) -> bool:
        with self._lock:
            if self._engine.view(PairView).state != "linked" or not self._session.alive():
                return False
            sv = self._engine.view(SessionView)
            if sv.line_peer:
                return False
            out, back = self._engine.view(OutView), self._engine.view(BackView)
            home = out.state == "home" and back.state in HOME_BACK
            for_move = out.step == "pkg"
            if not home and not for_move:
                return False
            sent = records.load_sent(self._state)
            self._capture = journal = self._maker.capture()
            self._st_seen(sv, home, sent)
            now = self._mono()
            if self._sending is not None:
                if now - self._sending[1] <= SENDING_STALE_S:
                    return False
                self._sending = None                      # без ответа дольше срока — несостоявшаяся
            if self._retry_at is not None and now < self._retry_at and not for_move:
                return False                              # прошлый отвергнут — повтор после отступа
            by_event = self._due_at is not None and now - self._due_at >= BATCH_S
            by_timer = self._timer_due()
            if journal and by_timer and self._snap_due(sent):
                by_event = True                           # плановый снимок журнала
            # шаг pkg переезда при журнале: снимок — только если изменилось что-то вне базы
            self._force_next = by_event and not (for_move and journal)
            return by_event or by_timer

    # ── сборка и отправка ────────────────────────────────────────────────────
    def build(self, *, force: bool = False) -> PkgBuilt | None:
        with self._lock:
            force, self._force_next = force or self._force_next, False
            started = self._mono()
            try:
                got = self._maker.make(force=force, reset=self._reset_at is not None)
            except PkgFailed as e:
                self._fail(e.fault, e.detail)
                raise
            except Exception as e:                        # noqa: BLE001 — прочее: код `other`, текст системы
                self._fail("other", type(e).__name__)
                raise PkgFailed("other", type(e).__name__) from None
            self._trouble = None
            if got is None:
                return None
            self._built, self._blob = got
            self._built_mono = started
            self._sending = (got[0].gen, self._mono())
            log.info("резерв: %s %d собран (%d КБ)", "снимок" if got[0].jrn else "пакет", got[0].gen,
                     got[0].size // 1024)
            return got[0]

    def _fail(self, fault: PkgFault, detail: str) -> None:
        if self._trouble is None or self._trouble.fault != fault or self._trouble.detail != detail:
            log.warning("резерв: пакет не собрался: %s %s", fault, detail)
            self._trouble = PkgTrouble(fault=fault, detail=detail[:200], since=self._clock.moment())

    def send(self) -> bool:
        with self._lock:
            built, blob = self._built, self._blob
        if built is None or blob is None:
            return False
        ok = self._session.alive()
        if ok:
            for i, part in enumerate(chunks(blob.hex())):
                if not self._session.say(Pkg(gen=built.gen, fp=built.fp, i=i, n=built.chunks, blob=part, mf=built.mf,
                                             db_size=built.db_size, jrn=built.jrn)):
                    ok = False
                    break
        with self._lock:
            self._blob = None                             # шифротекст в памяти больше не нужен
            if not ok:
                self._bump(None)
        return ok

    def _bump(self, why: RecvFault | None) -> None:
        """Отвергнут или не ушёл: отступ удвоением до `RETRY_MAX_S`; отправки больше нет."""
        self._sending = None
        self._bad_n += 1
        pause = min(RETRY_MAX_S, BATCH_S * 2 ** min(self._bad_n - 1, 16))
        self._retry_at = self._mono() + pause
        self._bad_why = why
        if self._bad_since is None:
            self._bad_since = self._clock.moment()

    # ── ответы второй стороны ────────────────────────────────────────────────
    def ok_in(self, word: PkgOk) -> None:
        with self._lock:
            self._sending = None
            self._retry_clear()
            sent = records.load_sent(self._state)
            pend = sent.pending
            if pend is None or pend.gen != word.gen or pend.fp != word.fp:
                log.info("резерв: pkg_ok на пакет %d не того поколения — пропущено", word.gen)
                return
            snap_next = sent.snap_next
            if pend.marks is not None:
                snap_next = str(self._clock.after(int(jitter(SNAP_DAY_S, TIMER_JITTER, self._rnd))))
            prev = sent.ok.gen if sent.ok is not None else 0
            done = Sent(ok=dataclasses.replace(pend, at=str(self._clock.moment())), pending=None, snap_next=snap_next,
                        acts=sent.acts)
            with self._kernel.tx(immediate=True, owner=OWNER) as cur:
                records.save_sent(self._state, done)
                if pend.marks is not None:
                    self._engine.send("jrn_meta", Event("word:pkg_ok", SnapAck(marks=pend.marks)), cur=cur)
                self._engine.send("out", Event(PKG_OK, PkgAck(gen=pend.gen, fp=pend.fp)), cur=cur)
            built = self._built_mono
            if self._due_at is not None and built is not None and self._due_at <= built:
                self._due_at = None                       # правка после сборки — в следующий пакет
            if pend.marks is not None and pend.marks.reset and self._reset_at is not None and built is not None \
                    and self._reset_at <= built:
                self._reset_at = None                     # сброс уехал снимком, собранным после просьбы
            # снимки слияния: без журнала — подтверждённого и прежнего поколения, при журнале не нужны
            self._bases.keep(() if pend.marks is not None else {pend.gen, prev} - {0})
            log.info("резерв: пакет %d подтверждён", pend.gen)

    def bad_in(self, word: PkgBad) -> None:
        with self._lock:
            self._bump(word.code)
            log.warning("резерв: пакет %d отвергнут: %s", word.gen, word.code)
            self._engine.send("out", Event(PKG_BAD, PkgBadBody(gen=word.gen, local=False, peer=word.code)))

    # ── исполнитель `Call(PkgBuild)` ─────────────────────────────────────────
    def execute(self, op: PkgBuild, key: str) -> Event:
        with self._lock:
            sent = records.load_sent(self._state)
            seen = next((a for a in sent.acts if a.key == key), None)
            if seen is not None:
                return _event(seen)
            act = self._run(op, key, sent)
            sent = records.load_sent(self._state)
            records.save_sent(self._state, dataclasses.replace(sent, acts=(*sent.acts, act)[-records.ACTS_MAX:]))
            return _event(act)

    def _run(self, op: PkgBuild, key: str, sent: Sent) -> Act:
        pend = sent.pending
        if self._sending is not None and pend is not None and self._mono() - self._sending[1] <= SENDING_STALE_S:
            return Act(key=key, kind=DONE, gen=pend.gen, fp=pend.fp)      # пакет уже в пути: ответ придёт
        journal = self._maker.capture()
        try:
            built = self.build(force=op.force and not journal)
            if built is None and sent.ok is None:
                built = self.build(force=True)            # подтверждённого нет — «тот же» сказать нечем
        except PkgFailed as e:
            return Act(key=key, kind=PKG_BAD, gen=0, local=True, fault=e.fault)
        if built is None:
            if sent.ok is None:
                return Act(key=key, kind=PKG_BAD, gen=0, local=True, fault="seal")   # ключей нет
            return Act(key=key, kind=DONE, gen=sent.ok.gen, fp=sent.ok.fp, unchanged=True)
        if not self.send():
            return Act(key=key, kind=PKG_BAD, gen=built.gen, local=True, fault="other")
        return Act(key=key, kind=DONE, gen=built.gen, fp=built.fp)

    # ── чтения ───────────────────────────────────────────────────────────────
    def trouble(self) -> PkgTrouble | None:
        with self._lock:
            if self._trouble is not None:
                return self._trouble
            if self._retry_at is not None and self._retry_at > self._mono():
                peer = self._bad_why
                return PkgTrouble(fault=_fault_of(peer) if peer is not None else "other",
                                  detail="" if peer is not None else "session", since=self._bad_since, peer=peer)
            return None


def _event(a: Act) -> Event:
    if a.kind == DONE:
        return Event(DONE, PkgGone(gen=a.gen, fp=a.fp, unchanged=a.unchanged))
    fault = _FAULTS.get(a.fault) if a.fault else None
    return Event(PKG_BAD, PkgBadBody(gen=a.gen, local=a.local, fault=fault))


__all__ = ["HOME_BACK", "HOSTING", "Sender"]
