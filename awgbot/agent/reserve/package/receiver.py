"""receiver.py — приём пакета второй стороны: части в сборку сессии, проверка заголовка, файл на диск, ответ.

Части складываются по поколению — одна сборка на сессию (новая сессия или новое поколение — прежняя прочь); больше
`MAX_CHUNKS` частей или целый больше `MAX_SIZE` — `pkg_bad{size}`. Целый: заголовок сверяется с поколением и
отпечатком слова (ключей не нужно), пакет — в `reserve/guest.pkg` атомарно (временный файл рядом, fsync, подмена,
fsync каталога; права 0600, каталог 0700): это опора приёма после смерти основы, её читает процесс открытия.
Отметка (поколение, отпечаток, размер, момент, поколение и отпечаток `M`, конверт DNS, размер её базы) — в
состоянии; пакет нового поколения ключей заменяет прежний. Хранилище её журнала подпакет не чистит: журналу —
событие `word:pkg` (`KeepSnap`: учтённое снимком; новая линия, первый снимок или её сброс — `reset`; пакет без журнала
после снимка — пустая линия и `reset`). Пока у меня её гость — `pkg_bad{busy}`: новый пакет сбил бы поколение
возврата. Снятие пакета (`drop`: удаление пары, конец приёма) — и хранилище её журнала.
"""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import InView, SessionView
from awgbot.agent.reserve.journal.model import KeepSnap
from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.package import records
from awgbot.agent.reserve.package.disk import write_atomic
from awgbot.agent.reserve.package.api import Session
from awgbot.agent.reserve.package.model import MAX_DB, MAX_SIZE, RECORD, PkgFailed, PkgIn, RecvFault
from awgbot.agent.reserve.package.records import InRec
from awgbot.agent.reserve.package.seal import Seal, record_of
from awgbot.agent.wire.pair.st import StPkg
from awgbot.agent.wire.pair.words import MAX_BLOB, MAX_CHUNKS, Pkg, PkgBad, PkgOk
from awgbot.proto.types import Bytes, Moment

log = logging.getLogger("awgbot.agent.reserve.package")

FOLDER: Final = "reserve"
FILE: Final = "guest.pkg"
NOT_HOSTING: Final = ("idle", "relaying")               # автомат `in`: её пользователей у меня нет
_MF: Final = re.compile(r"[0-9a-f]{16}")
_RECV: Final[dict[str, RecvFault]] = {"parts": "parts", "size": "size", "print": "print", "format": "format",
                                      "store": "store", "seal": "format", "other": "other"}


def _mprint(v: str) -> str:
    """Отпечаток `M` из слова: 16 знаков hex (регистр не важен) — он, иначе пусто (сверка ящиков — по номеру)."""
    s = str(v or "").lower()
    return s if _MF.fullmatch(s) else ""


class Receiver:
    def __init__(self, *, engine: Engine, session: Session, journal: JournalStore, seal: Seal, state: State,
                 clock: Clock, data_dir: str) -> None:
        self._engine: Final = engine
        self._session: Final = session
        self._journal: Final = journal
        self._seal: Final = seal
        self._state: Final = state
        self._clock: Final = clock
        self._path: Final = Path(data_dir) / FOLDER / FILE
        self._lock: Final = threading.RLock()
        self._asm: tuple[str, int, list[str | None]] | None = None    # (сессия, поколение, части)

    # ── части ────────────────────────────────────────────────────────────────
    def word_in(self, word: Pkg) -> None:
        with self._lock:
            reply = self._part(word)
        if reply is not None:
            self._session.say(reply)

    def _part(self, w: Pkg) -> PkgOk | PkgBad | None:
        if not 0 < w.n <= MAX_CHUNKS or not 0 <= w.i < w.n or len(w.blob) > MAX_BLOB:
            self._asm = None
            return PkgBad(gen=w.gen, code="size")
        sess = str(self._engine.view(SessionView).since or "")
        if self._asm is None or self._asm[0] != sess or self._asm[1] != w.gen or len(self._asm[2]) != w.n:
            self._asm = (sess, w.gen, [None] * w.n)          # одна сборка на сессию: прежнее поколение — прочь
        parts = self._asm[2]
        parts[w.i] = w.blob
        if any(p is None for p in parts):
            return None
        self._asm = None
        text = "".join(p for p in parts if p is not None)
        if len(text) > 2 * MAX_SIZE:
            return PkgBad(gen=w.gen, code="size")
        try:
            blob = bytes.fromhex(text)
        except ValueError:
            return PkgBad(gen=w.gen, code="parts")
        code = self._accept(w, blob)
        return PkgOk(gen=w.gen, fp=w.fp) if code is None else PkgBad(gen=w.gen, code=code)

    def _accept(self, w: Pkg, blob: bytes) -> RecvFault | None:
        if self._engine.view(InView).state not in NOT_HOSTING:
            return "busy"                                 # гость стартовал с прежнего пакета
        try:
            gen, m_gen, fp, has_dns = self._seal.header(blob)
        except PkgFailed as e:
            return _RECV.get(e.fault, "other")
        if gen != w.gen or fp != w.fp:
            return "print"
        prev = records.load_in(self._state)
        at = self._clock.moment()
        try:
            write_atomic(self._path, blob)               # пакет — опора переезда после смерти основы: на диск
            records.save_in(self._state, InRec(gen=gen, fp=fp, size=len(blob), at=str(at), m_gen=m_gen,
                                               mf=_mprint(w.mf), has_dns=has_dns,
                                               db_size=w.db_size if 0 <= w.db_size <= MAX_DB else 0, jrn=w.jrn))
            self._keep(w, prev, at)
        except OSError as e:
            log.warning("резерв: пакет %d не лёг на диск: %s", gen, type(e).__name__)
            return "store"
        log.info("резерв: принят пакет %d (%d КБ)", gen, len(blob) // 1024)
        return None

    def _keep(self, w: Pkg, prev: InRec | None, at: Moment) -> None:
        """Хранилищу журнала второй стороны — событие журналу: учтённое снимком и сброс; основа ушла без журнала —
        хранилище не нужно. Чистит хранилище журнал (там же и его отметка принятого)."""
        jrn = w.jrn
        if jrn is None:
            if prev is None or prev.jrn is None:
                return                                    # журнала не было и нет
            keep = KeepSnap(line="", e=0, snap_i=0, cb=0, at=at, reset=True)
        else:
            fresh = prev is None or prev.jrn is None or prev.jrn.line != jrn.line or jrn.reset
            keep = KeepSnap(line=jrn.line, e=jrn.e, snap_i=jrn.i, cb=jrn.cb, at=at, reset=fresh)
        try:
            self._engine.send("jrn_meta", Event("word:pkg", keep))
        except Exception as e:                            # noqa: BLE001 — пакет на диске: ответ второй стороне важнее
            log.warning("резерв: снимок принят, журналу не сказано: %s", type(e).__name__)

    # ── чтения ───────────────────────────────────────────────────────────────
    def _record(self) -> int | None:
        try:
            with open(self._path, "rb") as f:
                return record_of(f.read(5))
        except FileNotFoundError:
            return None
        except OSError:
            return 0

    def received(self) -> PkgIn | None:
        rec = records.load_in(self._state)
        if rec is None or not rec.gen or self._record() != RECORD:
            return None
        return PkgIn(gen=rec.gen, fp=rec.fp, size=Bytes(rec.size), at=Moment(rec.at), m_gen=rec.m_gen, mf=rec.mf,
                     has_dns=rec.has_dns, db_size=Bytes(rec.db_size))

    def st_part(self) -> StPkg:
        rec = records.load_in(self._state)
        return StPkg(gen=rec.gen, fp=rec.fp) if rec is not None else StPkg(gen=0, fp="")

    def drop(self) -> None:
        with self._lock:
            self._asm = None
            try:
                self._path.unlink()
            except OSError:
                pass
            records.save_in(self._state, None)
            try:
                self._journal.segments().wipe()
            except OSError as e:
                log.info("резерв: журнал второй стороны не снят: %s", type(e).__name__)


__all__ = ["FILE", "FOLDER", "NOT_HOSTING", "Receiver"]
