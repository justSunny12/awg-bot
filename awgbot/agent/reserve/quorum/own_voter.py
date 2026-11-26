"""own_voter.py — свои голосующие сервера пары о боте второй стороны: машины по интерфейсам зондов, их пробы и взгляды.

На каждом своём интерфейсе зонда (к ответчику второго сервера и к своему клону у него) живёт машина голосующего. Такт
держит машины и сокеты по желаемым интерфейсам и остаётся запасным путём сроков; оборот долгой задачи читает ответы и
исполняет сроки: пробы, досылки, смену взгляда. Смена взгляда на `see` и `uns` — слово `qview` второй стороне.

Каждая проба к ответчику второй стороны и каждый такт без такого голосующего говорят стороне лидера, ушла ли проба:
слепота своего зонда — её отметка. Голосующий к своему клону в слепоту не идёт.

Два замка. `lock` — память: под ним нет ни шва датаграмм, ни службы хоста, ни сессии, ни стороны лидера, ни шва
отметки удержания; чтения берут только его — их зовут из чужих потоков и транзакций. `order` (повторно входимый) —
вход целиком: такт, оборот и входы стороны кандидата не перемешивают пробы и слова. Память меняет только держатель
`order`, поэтому он читает её и вне `lock`. Такт держит `order` через службу хоста, поэтому оборот долгой задачи его
не ждёт: занят другим потоком — оборот пропущен; остальные входы ждут.

Момент взгляда — память процесса; базы здесь нет. Строки журнала — кодами, раз на эпизод: при первом сбое шага и
снова только после его удачи; ключей зондов, датаграмм и текста исключений в них нет.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.quorum.api import Spread, Voter, voter
from awgbot.agent.quorum.model import Adopt, ProbeDue, Timing, Viewed, VoterStep
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.model import PROBE_JITTER
from awgbot.agent.reserve.quorum.own_sock import ProbeSock
from awgbot.agent.reserve.quorum.probe_model import WantedProbe, probe_iface
from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.reserve.quorum.sock_model import REPLY_POLL_S, HoldMark, LeadOwn, OwnSeen
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.agent.wire.quorum.probe import Probe, Reply, View
from awgbot.agent.wire.quorum.words import QView, Target
from awgbot.proto.types import Addr4, IfName, Moment, Port

log = logging.getLogger("awgbot.agent.reserve")


@dataclass
class _Entry:
    """Голосующий на интерфейсе зонда. Цифры — на момент создания: смена настроек машину не пересоздаёт."""
    v: Voter
    timing: Timing
    l: Side                                              # линия ответчика
    me: Side                                             # свой узел
    sock: ProbeSock
    since: Moment                                        # момент взгляда по часам стены
    target: Target
    addr: Addr4                                          # свой адрес зонда
    resp: Addr4
    port: Port
    g: int = 0                                           # поколение состава линии ответчика; 0 — не названо
    wait_until: float | None = None                      # до какого момента ждёт ответа на ушедшую пробу

    @property
    def far(self) -> bool:
        """К ответчику второй стороны: его пробы — мера слепоты своего зонда."""
        return self.target == "h" and self.l != self.me


@dataclass(frozen=True)
class _Shot:
    name: IfName
    e: _Entry
    seq: int
    view: View
    epoch: int


@dataclass
class _Out:
    """Что шаги машин оставили на «после замка памяти»: пробы, слова, строки журнала."""
    shots: list[_Shot] = field(default_factory=list)
    words: list[QView] = field(default_factory=list)
    notes: list[tuple[str, tuple[object, ...]]] = field(default_factory=list)


class OwnVoters:
    def __init__(self, lead: LeadOwn, host: QuorumHost, session: Session, clock: Clock, mono: Callable[[], float],
                 spread: Spread, net: Callable[[], Dgram]) -> None:
        self._lead: Final = lead
        self._host: Final = host
        self._session: Final = session
        self._clock: Final = clock
        self._mono: Final = mono
        self._spread: Final = spread
        self._net: Final = net
        self.lock: Final = threading.Lock()
        self.order: Final = threading.RLock()
        self._entries: dict[IfName, _Entry] = {}
        self._mark: HoldMark | None = None
        self._told: set[str] = set()                     # шаги, чей сбой уже назван

    # ── такт ─────────────────────────────────────────────────────────────────
    def probe_tick(self, want: Mapping[IfName, WantedProbe]) -> None:
        """Голосующие и сокеты — по желаемым интерфейсам, затем сроки запасным путём. Исключения не выходят."""
        with self.order:
            bad = False
            try:
                self._plan(want)
            except Exception as x:                       # noqa: BLE001 — такт не роняет планировщик
                bad = self._failed("plan", x)
            try:
                self.turn()                              # запасной путь сроков: долгая задача могла стоять
            except Exception as x:                       # noqa: BLE001
                bad = self._failed("turn", x)
            if not bad:
                self._good("voter_tick")

    def _failed(self, step: str, x: BaseException) -> bool:
        if self._first("voter_tick"):
            log.warning("%s step=%s err=%s", "voter_tick", step, err(x))
        return True

    def _plan(self, want: Mapping[IfName, WantedProbe]) -> None:
        try:
            st = self._lead.st_part()
        except Exception as x:                           # noqa: BLE001 — не узнать: голосующие и сокеты прежние
            if self._first("voter_plan"):
                log.warning("%s err=%s", "voter_plan", err(x))
            return
        self._good("voter_plan")
        if st is None:
            self._drop(sorted(self._entries))            # пары нет: о слепоте говорить некому
            return
        self._drop([n for n, e in sorted(self._entries.items()) if n not in want or e.me != st.l])
        now = self._mono()
        failed: Exception | None = None
        for name in sorted(want):
            try:
                self._refresh(name, want[name], st, now)
            except Exception as x:                       # noqa: BLE001 — сбой одной записи: остальным нужны сокеты
                if failed is None:
                    failed = x
        for _, e in sorted(self._entries.items()):
            e.sock.open(e.addr)
        if not any(e.far for e in self._entries.values()):
            self._blind(False)                           # зонда к её ответчику нет — та же слепота
        if failed is not None:
            raise failed                                 # назовёт такт — когда остальные записи уже обработаны

    def _drop(self, names: Sequence[IfName]) -> None:
        for name in names:
            with self.lock:
                e = self._entries.pop(name)
            e.sock.close()
            log.info("%s iface=%s", "voter_gone", name)

    def _refresh(self, name: IfName, w: WantedProbe, st: StQuo, now: float) -> None:
        e = self._entries.get(name)
        if e is None:
            timing = Timing.of(st.tm, st.port)
            v = voter(w.l, st.l, timing)
            sock = ProbeSock(name, self._host, self._net(), self._mono)
            with self.lock:
                v.start(now)
                e = _Entry(v, timing, w.l, st.l, sock, self._clock.moment(), w.target, w.probe.addr,
                           w.probe.allowed, Port(st.port))
                self._entries[name] = e
            log.info("%s iface=%s", "voter_new", name)
        g = self._gen(w.l, st.l, e.g)
        moved = e.sock.opened and e.addr != w.probe.addr
        if moved:
            e.sock.close()                               # сокет привязан к прежнему адресу: с него пробы не уйдут
        with self.lock:
            e.target, e.addr, e.resp = w.target, w.probe.addr, w.probe.allowed
            e.port = w.port if w.port is not None else Port(st.port)
            e.g = g
            if moved:
                e.wait_until = None

    def _gen(self, l: Side, me: Side, was: int) -> int:
        """Поколение состава линии ответчика: её — по её `st`, своей — по предложенному составу; не названо — 0,
        не узнать — прежнее."""
        src = "own" if l == me else "peer"
        try:
            if l == me:
                m = self._lead.proposed()
                g = int(m.g) if m is not None else 0
            else:
                s = self._session.peer_st()
                q = s.quo if s is not None else None
                g = int(q.g) if q is not None and q.l == l else 0
        except Exception as e:                           # noqa: BLE001
            if self._first("voter_gen:" + src):
                log.warning("%s src=%s err=%s", "voter_gen", src, err(e))
            return was
        self._good("voter_gen:" + src)
        return g

    # ── оборот ───────────────────────────────────────────────────────────────
    def turn(self) -> None:
        """Ответы на свои пробы, затем сроки машин; пробы и слова уходят после замка памяти. Входа другого потока
        не ждёт: замок входов занят — ничего не сделано, эти сроки исполнит идущий такт своим оборотом."""
        # такт держит замок входов через службу хоста: ждать его здесь — остановить вместе с ним ответчик и срок
        # машины лидера, которые идут тем же оборотом долгой задачи
        if not self.order.acquire(blocking=False):
            return
        try:
            self._turn()
        finally:
            self.order.release()

    def _turn(self) -> None:
        now = self._mono()
        got = [(n, e.sock.drain()) for n, e in sorted(self._entries.items()) if e.sock.opened]
        out = _Out()
        with self.lock:
            mark = self._mark
        try:
            with self.lock:
                for name, datas in got:
                    e = self._entries[name]
                    for data in datas:
                        r = Reply.parse(data)
                        if r is None:
                            continue
                        e.wait_until = None
                        self._steps(name, e, e.v.reply_in(r, now), now, out)
                for name, e in sorted(self._entries.items()):
                    self._steps(name, e, e.v.tick(now), now, out)
        finally:
            # проба, которую машина уже сочла отправленной, уходит и при сбое шага соседней записи:
            # иначе её молчание машина приняла бы за пропуск ответа
            self._emit(out, mark, now)

    def _steps(self, name: IfName, e: _Entry, steps: Sequence[VoterStep], now: float, out: _Out) -> None:
        """Шаги машины — под замком памяти; всё, что идёт наружу, копится."""
        for s in steps:
            if isinstance(s, ProbeDue):
                seq = e.v.probe_out(now, e.timing.probe_s * self._spread(1 - PROBE_JITTER, 1 + PROBE_JITTER))
                out.shots.append(_Shot(name, e, seq, e.v.probe_view(), e.v.epoch()))
            elif isinstance(s, Viewed):
                e.since = self._clock.moment()
                out.notes.append(("%s iface=%s view=%s", ("voter_view", name, s.view)))
                # пропуск ответа — ещё не взгляд: словом не говорится. Взгляд о клоне (`r`) читает сторона
                # кандидата своей линии у голосующего напрямую; второй стороне он не нужен — приёмника у слова там нет
                if s.view != "sus" and e.target == "h":
                    out.words.append(QView(l=e.l, g=e.g, w=s.view, since=e.since, e=e.v.epoch(), t=e.target,
                                           i=e.v.info() if s.view == "see" else None))
            elif isinstance(s, Adopt):
                out.notes.append(("%s iface=%s epoch=%s", ("voter_epoch", name, s.epoch)))

    def _emit(self, out: _Out, mark: HoldMark | None, now: float) -> None:
        for fmt, args in out.notes:
            log.info(fmt, *args)
        for shot in out.shots:
            e = shot.e
            held = False
            if mark is not None and e.far and shot.view == "see":
                try:
                    held = bool(mark(now))
                except Exception as x:                   # noqa: BLE001 — проба уходит без отметки
                    if self._first("voter_hold"):
                        log.warning("%s err=%s", "voter_hold", err(x))
                else:
                    self._good("voter_hold")
            p = Probe(e.l, e.g or 1, e.me, shot.epoch, shot.view, shot.seq, held)
            sent = e.sock.send(p.encode(), (e.resp, e.port))
            with self.lock:
                if sent:
                    e.wait_until = now + e.timing.reply_s
                else:
                    e.v.unsent(shot.seq, now)            # ответа не ждать: время до неё — не молчание лидера
            if e.far:
                self._blind(sent)
        for word in out.words:
            try:
                self._session.say(word)                  # не ушло — повтора нет: взгляд спросит круг опроса
            except Exception as x:                       # noqa: BLE001
                if self._first("voter_say"):
                    log.warning("%s err=%s", "voter_say", err(x))
            else:
                self._good("voter_say")

    def _blind(self, sent: bool) -> None:
        try:
            self._lead.probe_sent(sent)
        except Exception as e:                           # noqa: BLE001 — отказ базы: отметку поправит следующая проба
            if self._first("voter_blind"):
                log.warning("%s err=%s", "voter_blind", err(e))
        else:
            self._good("voter_blind")

    def wait_s(self) -> float | None:
        now = self._mono()
        with self.lock:
            if not self._entries:
                return None
            terms = [e.v.deadline(now) for e in self._entries.values()]
            waiting = any(e.sock.opened and e.wait_until is not None and e.wait_until > now
                          for e in self._entries.values())
        left = [t - now for t in terms if t is not None]
        if waiting:
            left.append(REPLY_POLL_S)                    # ответ читается без ожидания — машине он нужен до срока пропуска
        return max(0.0, min(left)) if left else None

    def close(self) -> None:
        """Сокеты закрыты; голосующие и взгляды остаются, сокеты открывает ближайший такт без срока повтора."""
        with self.order:
            for _, e in sorted(self._entries.items()):
                with self.lock:
                    e.wait_until = None
                e.sock.close()

    # ── чтения: только замок памяти ──────────────────────────────────────────
    def view(self, name: IfName) -> View | None:
        with self.lock:
            e = self._entries.get(name)
            return e.v.view() if e is not None else None

    def seen(self, name: IfName) -> OwnSeen | None:
        now = self._mono()
        with self.lock:
            e = self._entries.get(name)
            if e is None:
                return None
            return OwnSeen(name=name, l=e.l, target=e.target, view=e.v.view(), since=e.since, epoch=e.v.epoch(),
                           last=e.v.last(), blind_s=e.v.blind_for(now))

    def names(self) -> tuple[IfName, ...]:
        with self.lock:
            return tuple(sorted(self._entries))

    # ── входы стороны кандидата ──────────────────────────────────────────────
    def epoch_in(self, name: IfName, e: int) -> bool:
        with self.order, self.lock:
            x = self._entries.get(name)
            return x is not None and bool(x.v.epoch_in(int(e)))

    def raise_to(self, name: IfName, e: int) -> bool:
        with self.order, self.lock:
            x = self._entries.get(name)
            if x is None:
                return False
            x.v.raise_to(int(e))
            return True

    def rollback(self, name: IfName) -> bool:
        with self.order, self.lock:
            x = self._entries.get(name)
            return x is not None and bool(x.v.rollback())

    def restart(self, name: IfName) -> bool:
        with self.order:
            with self.lock:
                x = self._entries.get(name)
                if x is None or not x.v.restart(self._mono()):
                    return False
                x.since = self._clock.moment()
                x.wait_until = None                      # взгляд начат заново: ответа на прежнюю пробу не ждут
            log.info("%s iface=%s", "voter_restart", name)
            return True

    def pause(self, l: Side, seconds: float) -> bool:
        with self.order, self.lock:
            x = self._entries.get(probe_iface(l, "h"))
            if x is None:
                return False
            x.v.pause(self._mono(), float(seconds))
            return True

    def hold_by(self, mark: HoldMark | None) -> None:
        with self.lock:
            self._mark = mark

    # ── память эпизодов ──────────────────────────────────────────────────────
    def _first(self, code: str) -> bool:
        with self.lock:
            if code in self._told:
                return False
            self._told.add(code)
            return True

    def _good(self, code: str) -> None:
        with self.lock:
            self._told.discard(code)


__all__ = ["OwnVoters"]
