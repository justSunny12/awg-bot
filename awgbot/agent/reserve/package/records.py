"""records.py — записи подпакета в состоянии резерва: отправленный пакет (`rsv_pkg_sent`) и принятый пакет второй
стороны (`rsv_pkg_in`). Литералы ключей — только здесь.

`rsv_pkg_sent` — последний подтверждённый пакет (поколение, отпечаток, логический отпечаток содержимого, момент
подтверждения, отметки журнала снимка, поколение `K`, срок планового снимка журнала), собранный и ждущий
подтверждения (`pending`) и исходы действия `PkgBuild` по ключам идемпотентности (последние `ACTS_MAX`).
`rsv_pkg_in` — что лежит в `reserve/guest.pkg`: поколение и отпечаток, размер, когда принят, поколение и отпечаток
её `M`, есть ли конверт DNS, размер её базы, отметки журнала снимка.

Форма строгая: незнакомое поле или не тот тип при чтении — `PkgFailed("store")` (разбора прежних форм нет).
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from typing import Any, Final, TypeVar, cast

from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.journal.store.model import SnapMarks
from awgbot.agent.reserve.package.model import PkgFailed
from awgbot.agent.wire.pair.words import PkgJrn

SENT: Final = "rsv_pkg_sent"
IN: Final = "rsv_pkg_in"
ACTS_MAX: Final = 32

T = TypeVar("T")


@dataclass(frozen=True)
class Built:
    """Собранный пакет: поколение, отпечаток, логический отпечаток, когда собран, отметки журнала снимка, `K`."""
    gen: int
    fp: str
    logical: str
    at: str
    k_gen: int
    marks: SnapMarks | None = None


@dataclass(frozen=True)
class Act:
    """Исход действия `PkgBuild` по ключу: имя события и поля тела."""
    key: str
    kind: str
    gen: int
    fp: str = ""
    unchanged: bool = False
    local: bool = False
    fault: str = ""
    peer: str = ""


@dataclass(frozen=True)
class Sent:
    ok: Built | None = None
    pending: Built | None = None
    snap_next: str = ""
    acts: tuple[Act, ...] = ()


@dataclass(frozen=True)
class InRec:
    gen: int
    fp: str
    size: int
    at: str
    m_gen: int
    mf: str
    has_dns: bool
    db_size: int
    jrn: PkgJrn | None = None


def _typed(cls: type[T], raw: object) -> T:
    """Датакласс из словаря по полям: незнакомое поле, нет обязательного, не тот вид скаляра — `PkgFailed`."""
    if not isinstance(raw, dict):
        raise PkgFailed("store")
    names = {f.name for f in dataclasses.fields(cast(Any, cls))}
    if set(raw) - names:
        raise PkgFailed("store")
    try:
        return cls(**raw)
    except TypeError:
        raise PkgFailed("store") from None


def _scalars(obj: object, names: dict[str, type]) -> None:
    for name, kind in names.items():
        v = getattr(obj, name)
        if kind is int and (isinstance(v, bool) or not isinstance(v, int)):
            raise PkgFailed("store")
        if kind is not int and not isinstance(v, kind):
            raise PkgFailed("store")


def _marks(raw: object) -> SnapMarks | None:
    if raw is None:
        return None
    m = _typed(SnapMarks, raw)
    _scalars(m, {"line": str, "e": int, "i": int, "cs": int, "cb": int, "month": str, "reset": bool,
                 "moved_e": int, "moved_upto": int})
    return m


def _built(raw: object) -> Built | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise PkgFailed("store")
    b = _typed(Built, {**raw, "marks": None})
    _scalars(b, {"gen": int, "fp": str, "logical": str, "at": str, "k_gen": int})
    return dataclasses.replace(b, marks=_marks(raw.get("marks")))


def jrn_of(m: SnapMarks | None) -> PkgJrn | None:
    """Открытая часть отметок снимка (`pkg{jrn}`): то, что второй стороне нужно для снятия учтённого (номер строки
    счётчиков `cs` — внутри: по нему видно, сколько раз устройства были активны)."""
    return None if m is None else PkgJrn(line=m.line, e=m.e, i=m.i, cb=m.cb, reset=m.reset)


def load_sent(state: State) -> Sent:
    raw = state.get(SENT)
    if not raw:
        return Sent()
    try:
        obj: Any = json.loads(raw)
    except ValueError:
        raise PkgFailed("store") from None
    if not isinstance(obj, dict) or set(obj) - {"ok", "pending", "snap_next", "acts"}:
        raise PkgFailed("store")
    acts = obj.get("acts", [])
    if not isinstance(acts, list):
        raise PkgFailed("store")
    out = Sent(ok=_built(obj.get("ok")), pending=_built(obj.get("pending")), snap_next=str(obj.get("snap_next", "")),
               acts=tuple(_typed(Act, a) for a in acts))
    for a in out.acts:
        _scalars(a, {"key": str, "kind": str, "gen": int, "fp": str, "unchanged": bool, "local": bool, "fault": str,
                     "peer": str})
    return out


def save_sent(state: State, sent: Sent) -> None:
    def built(b: Built | None) -> object:
        return None if b is None else dataclasses.asdict(b)
    state.put(SENT, json.dumps({"ok": built(sent.ok), "pending": built(sent.pending), "snap_next": sent.snap_next,
                                "acts": [dataclasses.asdict(a) for a in sent.acts[-ACTS_MAX:]]},
                               sort_keys=True, separators=(",", ":")), skip_same=True)


def load_in(state: State) -> InRec | None:
    raw = state.get(IN)
    if not raw:
        return None
    try:
        obj: Any = json.loads(raw)
    except ValueError:
        raise PkgFailed("store") from None
    if not isinstance(obj, dict):
        raise PkgFailed("store")
    jrn = obj.get("jrn")
    rec = _typed(InRec, {**obj, "jrn": None})
    _scalars(rec, {"gen": int, "fp": str, "size": int, "at": str, "m_gen": int, "mf": str, "has_dns": bool,
                   "db_size": int})
    if jrn is not None:
        j = _typed(PkgJrn, jrn)
        _scalars(j, {"line": str, "e": int, "i": int, "cb": int, "reset": bool})
        rec = dataclasses.replace(rec, jrn=j)
    return rec


def save_in(state: State, rec: InRec | None) -> None:
    if rec is None:
        state.delete(IN)
        return
    state.put(IN, json.dumps(dataclasses.asdict(rec), sort_keys=True, separators=(",", ":")))


def keys() -> tuple[str, str]:
    """Ключи подпакета — удалению пары."""
    return SENT, IN


__all__ = ["ACTS_MAX", "Act", "Built", "IN", "InRec", "SENT", "Sent", "jrn_of", "keys", "load_in",
           "load_sent", "save_in", "save_sent"]
