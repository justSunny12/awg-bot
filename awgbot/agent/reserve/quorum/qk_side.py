"""qk_side.py — ключ кворума стороны сервера: многочлен в записи `rsv_qkeys`, его держатели и слово `qkeys`.

Автомат `quorum_lead` просит многочлен действиями `QKeysSync` / `QKeysDrop` (`execute`) и читает ключ без секретов
(`info`). Держатели подтверждают многочлен: второй сервер — словом `qkeys_ok` (`ok_in`), свой шлюз — отпечатком в
снимке (`gw_snap`); там же шлюз сообщает, что отдавал точку (отметка ключей пары). Точка шлюза разделу документа —
`point`. Слово `qkeys` второму серверу и довоз сорвавшейся смены документа — `tick`.

Порядок записей один: «прочитал — изменил — записал» одной транзакцией с замком записи с первой строки. Чтения
(`info`, `point`) транзакций не открывают: их зовут из чужих транзакций. Соседи (`session.say`,
`slots.channel_touch`, `keys.mark`) зовутся вне транзакции и вне замка памяти.

Память процесса: какая «пятёрка» слова `qkeys` (поколение и отпечаток `M`, поколение кода, номер и отпечаток
многочлена) подтверждена и когда ушла в последний раз. После перезапуска она пуста — слово уходит заново один раз,
подтверждения держателей на диске целы.

Точек, ящиков и отпечатка отданной точки в строках журнала нет; у исключений соседей в журнал идёт только имя типа.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Callable, Final, TypeVar

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X, KeysError
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum import qk_record
from awgbot.agent.reserve.quorum.model import (EV_QKEYS, QF_MAX, QKEYS_DONE_KEEP, QKEYS_RESEND_S, Holder, QKeysAct,
                                               QKeysDone, QKeysDrop, QKeysInfo, QKeysState, QKeysSync)
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.wire.gwchan.doc import QuorumPoint
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum.nodes import Side, gateway_node, other_side
from awgbot.agent.wire.quorum.words import QKeys, QKeysOk

log = logging.getLogger("awgbot.agent.reserve")

OWNER: Final = "reserve"
_PG_TOLD_MAX: Final = 256                    # пар (слот, отпечаток), о которых строка уже сказана, — не больше
_ACTS: Final = (QKeysSync, QKeysDrop)

Five = tuple[int, str, int, int | None, str | None]
T = TypeVar("T")


def _outcome(rec: QKeysState | None, key: str) -> QKeysDone | None:
    if rec is not None:
        for k, done in rec.done:
            if k == key:
                return done
    return None


def _with_done(rec: QKeysState, key: str, done: QKeysDone) -> QKeysState:
    return replace(rec, done=(*rec.done, (key, done))[-QKEYS_DONE_KEEP:])


def _old_prints(rec: QKeysState) -> tuple[str, ...]:
    return (*rec.old_qf, rec.qf)[-QF_MAX:] if rec.qf else rec.old_qf


def _gw_slots(*recs: QKeysState | None) -> list[int]:
    return sorted({h.x - GATEWAY_X0 for rec in recs if rec is not None for h in rec.holders if h.x != RESERVE_X})


def _poly(rec: QKeysState | None, m_gen: int) -> tuple[QKeysState, str] | None:
    """Многочлен записи к поколению `M` ящика кода и точка второго сервера на нём; такого нет — `None`."""
    if rec is None or rec.t <= 0 or rec.m_gen != m_gen:
        return None
    for x, y in rec.points:
        if x == RESERVE_X:
            return rec, y
    return None


class QkSide:
    def __init__(self, kernel: Kernel, state: State, keys: Keys, session: Session, store: PairStore,
                 slots: slots_api.Api, clock: Clock, mono: Callable[[], float]) -> None:
        self._kernel: Final = kernel
        self._state: Final = state
        self._keys: Final = keys
        self._session: Final = session
        self._store: Final = store
        self._slots: Final = slots
        self._clock: Final = clock
        self._mono: Final = mono
        self._lock: Final = threading.Lock()
        self._acked: Five | None = None                  # подтверждённая пятёрка слова `qkeys`
        self._sent: tuple[Five, float] | None = None     # последняя удачная отправка: пятёрка и когда
        self._touched: dict[int, float] = {}             # повтор `channel_touch` тактом: слот → когда
        self._pg_told: set[tuple[int, str]] = set()
        self._bad_told = False
        self._say_bad = False

    # ── общее ────────────────────────────────────────────────────────────────
    def _side(self) -> Side | None:
        peer = self._store.peer()
        if peer is None:
            return None
        side: Side = "a" if peer.role == "inviter" else "b"
        return side

    def _read(self) -> QKeysState | None:
        try:
            return qk_record.load(self._state.get(qk_record.KEY))
        except qk_record.QkBad as e:
            with self._lock:
                told, self._bad_told = self._bad_told, True
            if not told:
                log.warning("%s field=%s", "qkeys_bad", e.field)
            return None

    def _change(self, fn: Callable[[QKeysState | None], tuple[QKeysState | None, T]]) -> T:
        """Прочитать запись, изменить, записать — одной транзакцией с замком записи с первой строки. `fn` отдаёт
        (новая запись или `None` — писать нечего, ответ)."""
        with self._kernel.tx(immediate=True, owner=OWNER):
            new, out = fn(self._read())
            if new is not None:
                self._state.put(qk_record.KEY, qk_record.dump(new))
            return out

    def _forget(self) -> None:
        with self._lock:
            self._acked = None
            self._sent = None
            self._touched = {}
            self._pg_told = set()
            self._say_bad = False

    def _touch(self, slot: int | None) -> bool:
        try:
            self._slots.channel_touch(slot)
        except Exception as e:                           # noqa: BLE001 — сбой соседа многочлен не отменяет
            log.warning("%s slot=%s err=%s", "qkeys_touch", slot, type(e).__name__)
            return False
        return True

    def _mark_said(self, q_gen: int, xs: set[int]) -> None:
        """Отметка «многочлен `q_gen` сказан» держателям `xs`, у кого её ещё нет; многочлен уже другой — ничего."""
        at = self._clock.moment()

        def fn(rec: QKeysState | None) -> tuple[QKeysState | None, None]:
            if rec is None or rec.t <= 0 or rec.q_gen != q_gen:
                return None, None
            holders = tuple(replace(h, said_at=at) if h.x in xs and h.said_at is None else h for h in rec.holders)
            return (None if holders == rec.holders else replace(rec, holders=holders)), None
        self._change(fn)

    # ── действия автомата ────────────────────────────────────────────────────
    def execute(self, op: QKeysAct, key: str) -> Event:
        if not isinstance(op, _ACTS):
            raise TypeError(f"не действие ключа кворума: {type(op).__name__}")

        def fn(prev: QKeysState | None) -> tuple[QKeysState | None,
                                                 tuple[QKeysDone, QKeysState | None, QKeysState | None, bool, bool]]:
            was = _outcome(prev, key)
            if was is not None:
                return None, (was, prev, prev, False, True)    # повтор движка или повтор после перезапуска
            lost = prev is None and self._state.get(qk_record.KEY) is not None
            new, out = self._act(prev, op, key)
            return new, (out, prev, prev if new is None else new, True, lost)
        done, prev, now, fresh, lost = self._change(fn)
        if not done.ok:
            return Event(EV_QKEYS, done)
        if fresh and done.op == "sync" and now is not None:
            log.info("%s q_gen=%s t=%s", "qkeys_new", done.q_gen, now.t)
        elif fresh and prev is not None and prev.t > 0:
            log.info("%s q_gen=%s", "qkeys_drop", prev.q_gen)
        with self._lock:
            # слово после действия — новое, даже когда его пятёрка совпала с подтверждённой раньше (снятие
            # многочлена возвращает пятёрку слова без него): потерянное такт обязан повторять
            self._acked = None
        # оба шага идемпотентны: при повторе ключа идут снова — прошлый раз процесс мог упасть между ними
        if lost:
            # кто держал точки до действия, не узнать (повтор после падения, запись не разобралась) — смена всем слотам
            said = {h.x for h in now.holders if h.x != RESERVE_X} if self._touch(None) and now is not None else set()
        else:
            said = {slot + GATEWAY_X0 for slot in _gw_slots(prev, now) if self._touch(slot)}
        side = self._side()
        sent = self._say(side, force=True) if side is not None else None
        if now is not None and now.t > 0:
            if sent == now.q_gen:
                said.add(RESERVE_X)
            said &= {h.x for h in now.holders}
            if said:
                try:
                    self._mark_said(now.q_gen, said)
                except Exception as e:                   # noqa: BLE001 — действие зафиксировано, отметку довезёт такт
                    log.warning("%s err=%s", "qkeys_said", type(e).__name__)
        return Event(EV_QKEYS, done)

    def _act(self, prev: QKeysState | None, op: QKeysAct, key: str) -> tuple[QKeysState | None, QKeysDone]:
        """(запись после действия или `None` — писать нечего, исход)."""
        if isinstance(op, QKeysDrop):
            out = QKeysDone("drop", True)
            if prev is None:
                return None, out
            return _with_done(replace(prev, t=0, qf="", box="", points=(), holders=(), old_qf=_old_prints(prev)),
                              key, out), out
        side = self._side()
        if side is None:
            return None, QKeysDone("sync", False)
        try:
            sh = self._keys.shares(op.xs, op.t)
        except KeysError as e:
            if e.fault == "none":
                return None, QKeysDone("sync", False)
            raise
        ys = {p.x: p.y for p in sh.points}
        if any(x not in ys for x in op.xs):
            raise ValueError("shares")
        holders = tuple(Holder(node=other_side(side) if x == RESERVE_X else gateway_node(side, x - GATEWAY_X0), x=x)
                        for x in op.xs)
        q_gen = 1 if prev is None else prev.q_gen + 1
        out = QKeysDone("sync", True, q_gen, sh.qf, prev is None or prev.t == 0)
        new = QKeysState(m_gen=sh.gen, t=sh.t, q_gen=q_gen, qf=sh.qf, box=sh.box,
                         points=tuple((x, ys[x]) for x in op.xs), holders=holders,
                         old_qf=_old_prints(prev) if prev is not None and prev.m_gen == sh.gen else (),
                         done=() if prev is None else prev.done)
        return _with_done(new, key, out), out

    # ── чтения ───────────────────────────────────────────────────────────────
    def info(self) -> QKeysInfo | None:
        rec = self._read()
        if rec is None or rec.t <= 0:
            return None
        return QKeysInfo(m_gen=rec.m_gen, t=rec.t, q_gen=rec.q_gen, qf=rec.qf, holders=rec.holders)

    def point(self, slot: int) -> QuorumPoint | None:
        rec = self._read()
        if rec is None or rec.t <= 0 or slot < 1:
            return None
        for x, y in rec.points:
            if x == slot + GATEWAY_X0:
                return QuorumPoint(x=x, y=y, q_gen=rec.q_gen, qf=rec.qf)
        return None

    # ── подтверждения держателей ─────────────────────────────────────────────
    def ok_in(self, word: QKeysOk) -> bool:
        side = self._side()
        if side is None or word.l != side:
            return False
        try:
            box = self._keys.code_box()
            code = self._keys.info().code
        except KeysError:
            box, code = None, 0

        def fn(rec: QKeysState | None) -> tuple[QKeysState | None, Five | None]:
            if box is None or (word.m_gen, word.mf) != (box.gen, box.mf) or word.c_gen != code:
                return None, None
            poly = _poly(rec, box.gen)
            if poly is None:
                return None, ((box.gen, box.mf, code, None, None) if not word.q_gen else None)
            now = poly[0]
            if word.q_gen != now.q_gen or word.qf != now.qf:
                return None, None                        # в том числе подтверждение прежнего многочлена
            holders = tuple(replace(h, ok=True) if h.x == RESERVE_X and not h.ok else h for h in now.holders)
            return ((None if holders == now.holders else replace(now, holders=holders)),
                    (box.gen, box.mf, code, now.q_gen, now.qf))
        five = self._change(fn)
        if five is None:
            log.warning("%s", "qkeys_ok_foreign")
            return True
        with self._lock:
            self._acked = five
        return True

    def gw_snap(self, slot: int, quo: QuoSnap | None) -> None:
        if quo is None or slot < 1:
            return
        x, q, qf = slot + GATEWAY_X0, quo.q, quo.qf

        def turned(rec: QKeysState | None) -> QKeysState | None:
            """Запись с новым подтверждением шлюза; менять нечего — `None`."""
            if rec is None or rec.t <= 0:
                return None
            ok = q == rec.q_gen and qf in (rec.qf, "")
            holders = tuple(replace(h, ok=ok) if h.x == x and h.ok != ok else h for h in rec.holders)
            return None if holders == rec.holders else replace(rec, holders=holders)

        rec = self._read()
        # снимки идут часто: замок записи берётся, только когда подтверждение меняется
        if turned(rec) is not None:
            rec = self._change(lambda cur: (turned(cur), cur))
        if quo.pg and rec is not None:
            self._given(slot, quo.pg, rec)

    def _given(self, slot: int, pg: str, rec: QKeysState) -> None:
        """Шлюз отдавал точку многочлена нынешнего `M` — отметка ключей пары «мог стать известен»."""
        try:
            if rec.m_gen != self._keys.info().m:
                return
            if pg not in (rec.qf, *rec.old_qf):
                with self._lock:
                    tell = (slot, pg) not in self._pg_told and len(self._pg_told) < _PG_TOLD_MAX
                    if tell:
                        self._pg_told.add((slot, pg))
                if tell:
                    log.warning("%s slot=%s", "qkeys_pg_foreign", slot)
                return
            if self._keys.marked() is None and self._keys.mark("share", "foreign_open"):
                log.warning("%s slot=%s", "qkeys_point_given", slot)
        except KeysError as e:
            log.warning("%s slot=%s keys=%s", "qkeys_mark", slot, e.fault)

    # ── слово `qkeys` и такт ─────────────────────────────────────────────────
    def _say_failed(self, why: str) -> None:
        with self._lock:
            told, self._say_bad = self._say_bad, True
        if not told:                                     # раз на эпизод: такт пробует каждые несколько секунд
            log.warning("%s err=%s", "qkeys_say", why)

    def _say(self, side: Side, *, force: bool) -> int | None:
        """Слово `qkeys` второму серверу, если пора (`force` — без срока и без оглядки на подтверждение). Ответ —
        номер многочлена в ушедшем слове; слово не ушло или многочлена в нём нет — `None`."""
        try:
            box = self._keys.code_box()
            code = self._keys.info().code
        except KeysError as e:
            self._say_failed(f"keys:{e.fault}")
            return None
        if box is None:
            return None                                  # ящик кода заведёт шаг такта автомата
        poly = _poly(self._read(), box.gen)
        word = QKeys(l=side, m_gen=box.gen, x=RESERVE_X, c_gen=code, cy=box.point, cbox=box.box, mf=box.mf)
        five: Five = (box.gen, box.mf, code, None, None)
        if poly is not None:
            rec, y = poly
            word = replace(word, q_gen=rec.q_gen, thr=rec.t, y=y, qbox=rec.box, qf=rec.qf)
            five = (box.gen, box.mf, code, rec.q_gen, rec.qf)
        at = self._mono()
        with self._lock:
            if not force:
                if self._acked == five:
                    return None
                if self._sent is not None and self._sent[0] == five and at - self._sent[1] < QKEYS_RESEND_S:
                    return None
        try:
            sent = bool(self._session.say(word))
        except Exception as e:                           # noqa: BLE001 — слово уйдёт следующим тактом
            self._say_failed(type(e).__name__)
            return None
        if not sent:
            return None
        with self._lock:
            self._sent = (five, at)
            self._say_bad = False
        return poly[0].q_gen if poly is not None else None

    def tick(self) -> None:
        side = self._side()
        if side is None:
            # запасной путь: процесс упал между удалением пары и `unpaired` — запись прежней пары новой не годится
            if self._state.get(qk_record.KEY) is not None:
                with self._kernel.tx(immediate=True, owner=OWNER):
                    self._state.delete(qk_record.KEY)
            self._forget()
            return
        self._say(side, force=False)
        rec = self._read()
        if rec is None or rec.t <= 0:
            with self._lock:
                self._touched = {}
            return
        said: set[int] = set()
        with self._lock:
            # долг по диску, а не по этому такту: слово ушло раньше, а запись отметки тогда отказала
            told = self._sent is not None and self._sent[0][3:] == (rec.q_gen, rec.qf)
        if told and any(h.x == RESERVE_X and h.said_at is None for h in rec.holders):
            said.add(RESERVE_X)
        # смена документа, сорвавшаяся после действия; сказанному держателю документ довозит канал слота
        pending = sorted(h.x - GATEWAY_X0 for h in rec.holders
                         if h.x != RESERVE_X and not h.ok and h.said_at is None)
        at = self._mono()
        with self._lock:
            self._touched = {s: t for s, t in self._touched.items() if s in pending}
            due = [s for s in pending if s not in self._touched or at - self._touched[s] >= QKEYS_RESEND_S]
            for s in due:
                self._touched[s] = at
        said |= {s + GATEWAY_X0 for s in due if self._touch(s)}
        if said:
            self._mark_said(rec.q_gen, said)

    def unpaired(self) -> None:
        # своей транзакции нет: удаление ложится в транзакцию события `unpair` вызывающего потока
        if self._state.get(qk_record.KEY) is not None:
            self._state.delete(qk_record.KEY)
        self._forget()

    def session_new(self) -> None:
        with self._lock:
            self._acked = None
            self._sent = None


__all__ = ["QkSide"]
