"""cand_keys.py — ключи линии второй стороны у этого сервера (сторона резерва): приём слова `qkeys`, запись
`rsv_qkeys_in`, чтения снимку фактов `quorum_cand` и входам процесса открытия.

Вторая сторона — лидер своей линии — шлёт словом `qkeys` точку этого сервера на прямой кода и ящик кода, а пока её
кворум решает — ещё точку на многочлене и ящик кворума. Слово принимается целиком либо не принимается вовсе; запись
ложится на диск раньше ответа `qkeys_ok`: ответ без записи оставил бы её с подтверждением ключей, которых здесь нет.
Не ушёл ответ — она повторит слово.

Поколение `M` — пара (номер, отпечаток): тот же номер с другим отпечатком — другое поколение (основа восстановлена
из копии). Запись держит два поколения: её пакет у меня может быть ещё прежнего `M`, и открывать его нужно прежними
ключами — чтения выбирают поколение по отметке пакета.

Своя запись многочлена лидера (`rsv_qkeys`, `qk_side`) — другой ключ состояния: у записей разные хозяева и разная
жизнь. Точек и ящиков в строках журнала нет.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Final, Protocol

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.pair.keys.crypto import BOX_LEN
from awgbot.agent.reserve.pair.keys.model import M_LEN, RESERVE_X
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum import cand_krec
from awgbot.agent.reserve.quorum.cand_model import PeerKeys, PeerKeysState, PeerQ
from awgbot.agent.reserve.quorum.qk_side import OWNER
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.wire.quorum.nodes import Side, other_side
from awgbot.agent.wire.quorum.words import QKeys, QKeysOk
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")


class _OfM(Protocol):
    @property
    def m_gen(self) -> int: ...

    @property
    def mf(self) -> str: ...


def _m(z: _OfM) -> tuple[int, str]:
    """Поколение `M`: номер и отпечаток."""
    return int(z.m_gen), str(z.mf)


def _hex_of(v: object, size: int) -> bool:
    """Hex ровно `size` байт (разбор байт терпит пробелы — длина строки сверяется отдельно)."""
    if not isinstance(v, str) or len(v) != 2 * size:
        return False
    try:
        return len(bytes.fromhex(v)) == size
    except ValueError:
        return False


def _fault(word: QKeys) -> str | None:
    """Чем слово не годится — именем поля (`poly` — часть многочлена названа не вся); годится — `None`."""
    if word.x != RESERVE_X:
        return "x"
    if not _hex_of(word.cy, M_LEN):
        return "cy"
    if not _hex_of(word.cbox, BOX_LEN):
        return "cbox"
    named = [v is not None for v in (word.q_gen, word.thr, word.y, word.qbox, word.qf)]
    if not any(named):
        return None
    if not all(named):
        return "poly"
    if not _hex_of(word.y, M_LEN):
        return "y"
    if not _hex_of(word.qbox, BOX_LEN):
        return "qbox"
    if not word.qf:
        return "qf"
    if not word.q_gen:
        return "q_gen"
    if not word.thr or word.thr < 2:
        # лидер порога меньше двух не выдаёт, вход процесса его не берёт; запись с таким не прочлась бы
        return "thr"
    return None


def _record(word: QKeys, at: Moment) -> PeerKeys:
    rec = PeerKeys(l=word.l, m_gen=word.m_gen, mf=word.mf, c_gen=word.c_gen, cy=word.cy, cbox=word.cbox, at=at)
    if (word.q_gen is None or word.thr is None or word.y is None or word.qbox is None or word.qf is None):
        return rec
    return replace(rec, q_gen=word.q_gen, thr=word.thr, qf=word.qf, y=word.y, qbox=word.qbox)


def _next(old: PeerKeysState | None, rec: PeerKeys) -> PeerKeysState | None:
    """Запись после принятого слова; `None` — писать нечего (слово то же: момент первого приёма цел)."""
    if old is None or old.cur.l != rec.l:
        # запись другой линии — от прежней пары (процесс упал до снятия ключа): нынешней она не годится
        return PeerKeysState(cur=rec, prev=None)
    if replace(old.cur, at=rec.at) == rec:
        return None
    if _m(old.cur) != _m(rec):
        return PeerKeysState(cur=rec, prev=old.cur)
    return PeerKeysState(cur=rec, prev=old.prev)


class PeerKeysSide:
    def __init__(self, kernel: Kernel, state: State, session: Session, store: PairStore, clock: Clock) -> None:
        self._kernel: Final = kernel
        self._state: Final = state
        self._session: Final = session
        self._store: Final = store
        self._clock: Final = clock
        self._lock: Final = threading.Lock()
        self._bad_told = False

    # ── общее ────────────────────────────────────────────────────────────────
    def _side(self) -> Side | None:
        """Своя линия по строке пары: пригласивший — `a`, принявший — `b`; пары нет — `None`."""
        peer = self._store.peer()
        if peer is None:
            return None
        side: Side = "a" if peer.role == "inviter" else "b"
        return side

    def _read(self) -> PeerKeysState | None:
        try:
            return cand_krec.load(self._state.get(cand_krec.KEY))
        except cand_krec.KrecBad as e:
            with self._lock:
                told, self._bad_told = self._bad_told, True
            if not told:
                log.warning("%s field=%s", "qkeys_in_bad", e.field)
            return None                                  # следующее принятое слово запись заменит

    # ── слово второй стороны ─────────────────────────────────────────────────
    def qkeys_in(self, word: QKeys) -> bool:
        """Обработчик таблицы слов: `True` — слово моё (принято либо отвергнуто), `False` — не моё: следующему."""
        mine = self._side()
        if mine is None or word.l != other_side(mine):
            return False
        fault = _fault(word)
        if fault is not None:
            log.warning("%s field=%s", "qkeys_in_refused", fault)
            return True
        rec = _record(word, Moment(self._clock.moment()))
        with self._kernel.tx(immediate=True, owner=OWNER):
            new = _next(self._read(), rec)
            if new is not None:
                self._state.put(cand_krec.KEY, cand_krec.dump(new))
        if new is not None:
            log.info("%s l=%s m_gen=%d c_gen=%d q_gen=%d thr=%d", "qkeys_in_taken", rec.l, rec.m_gen, rec.c_gen,
                     rec.q_gen, rec.thr)
        ok = QKeysOk(l=rec.l, m_gen=rec.m_gen, c_gen=rec.c_gen, mf=rec.mf, q_gen=rec.q_gen or None,
                     qf=rec.qf or None)
        try:
            self._session.say(ok)                        # не ушёл — вторая сторона повторит `qkeys`
        except Exception as e:                           # noqa: BLE001 — запись на диске, ответ уйдёт на повтор слова
            log.warning("%s err=%s", "qkeys_in_ack_failed", type(e).__name__)
        return True

    # ── чтения ───────────────────────────────────────────────────────────────
    def chosen(self, pkg: PkgIn | None) -> PeerKeys | None:
        """Ключи поколения, которым открывается её пакет у меня: последние принятые, а пока пакет прежнего `M` —
        прежние. Записи нет — `None`. Секрет: только входам процесса открытия."""
        rec = self._read()
        if rec is None:
            return None
        if rec.prev is not None and pkg is not None and _m(rec.cur) != _m(pkg) and _m(rec.prev) == _m(pkg):
            return rec.prev
        return rec.cur

    def info(self, pkg: PkgIn | None) -> PeerQ | None:
        k = self.chosen(pkg)
        if k is None:
            return None
        return PeerQ(q_gen=k.q_gen, qf=k.qf, thr=k.thr, own=bool(k.y), box=bool(k.qbox))

    def code_box(self, pkg: PkgIn | None) -> bool:
        """У выбранного поколения есть ящик кода, и оно того же `M` (номер и отпечаток), что пакет; пакета нет —
        ложь. Читатель — снимок фактов приёма (`take.model.InFacts.code_box`)."""
        k = self.chosen(pkg)
        return k is not None and pkg is not None and bool(k.cbox) and _m(k) == _m(pkg)

    def unpaired(self) -> None:
        # своей транзакции нет: удаление ложится в транзакцию события `unpair` вызывающего потока
        if self._state.get(cand_krec.KEY) is not None:
            self._state.delete(cand_krec.KEY)


__all__ = ["PeerKeysSide"]
