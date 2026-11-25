"""qk_record.py — запись ключа кворума в состоянии (`rsv_qkeys`): форма и строгий разбор.

Одна строка JSON (ключи по алфавиту, без пробелов): поколение `M` (`m_gen`), порог (`t`; 0 — многочлена нет), номер
и отпечаток многочлена (`q_gen`, `qf`), ящик кворума (`box`), точки держателей парами `[x, y]` (`points`), держатели
(`holders`: узел, `x`, подтвердил ли, когда многочлен сказан ему впервые), отпечатки прежних многочленов того же `M`
(`old_qf`), исходы последних действий автомата по ключу идемпотентности (`done`).

Запись — секрет и в копию не идёт: её потеря — новый многочлен, а не отказ. Поэтому разбор строгий и прежних форм
нет: незнакомое или пропавшее поле, значение не того вида, число вне пределов типа — `QkBad`; в его тексте только имя
поля, значений нет. Литерал имени ключа — только здесь.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Final, cast

from awgbot.agent.reserve.quorum.model import QF_MAX, QKEYS_DONE_KEEP, Holder, QKeysDone, QKeysState
from awgbot.agent.wire.quorum.nodes import parse_node
from awgbot.proto.types import Moment

KEY: Final = "rsv_qkeys"

_FIELDS: Final = frozenset({"m_gen", "t", "q_gen", "qf", "box", "points", "holders", "old_qf", "done"})
_HOLDER: Final = frozenset({"node", "x", "ok", "said_at"})
_DONE: Final = frozenset({"op", "ok", "q_gen", "qf", "first"})
_OPS: Final = ("sync", "drop")
_X_MAX: Final = 254                          # пределы — типов `model.QKeysState`
_PRINT_MAX: Final = 16
_SECRET_MAX: Final = 256
_MOMENT_MAX: Final = 40


class QkBad(Exception):
    """Запись не по форме; `field` — имя поля (значений в тексте нет: запись — секрет)."""

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field: Final = field


def _int(v: object, field: str, lo: int, hi: int | None = None) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < lo or (hi is not None and v > hi):
        raise QkBad(field)
    return v


def _bool(v: object, field: str) -> bool:
    if not isinstance(v, bool):
        raise QkBad(field)
    return v


def _str(v: object, field: str, limit: int) -> str:
    if not isinstance(v, str) or len(v) > limit:
        raise QkBad(field)
    return v


def _hex(v: object, field: str) -> str:
    s = _str(v, field, _SECRET_MAX)
    try:
        bytes.fromhex(s)
    except ValueError:
        raise QkBad(field) from None
    return s


def _list(v: object, field: str, limit: int) -> list[object]:
    if not isinstance(v, list) or len(v) > limit:
        raise QkBad(field)
    return cast(list[object], v)


def _obj(v: object, field: str, keys: frozenset[str]) -> dict[str, object]:
    if not isinstance(v, dict) or set(v) != keys:
        raise QkBad(field)
    return cast(dict[str, object], v)


def _pair(v: object, field: str) -> tuple[object, object]:
    if not isinstance(v, list) or len(v) != 2:
        raise QkBad(field)
    return v[0], v[1]


def _point(v: object) -> tuple[int, str]:
    x, y = _pair(v, "points")
    return _int(x, "points", 1, _X_MAX), _hex(y, "points")


def _holder(v: object) -> Holder:
    d = _obj(v, "holders", _HOLDER)
    node = _str(d["node"], "holders", 3)
    try:
        parse_node(node)
    except ValueError:
        raise QkBad("holders") from None
    said = d["said_at"]
    if said is not None:
        try:
            datetime.fromisoformat(_str(said, "holders", _MOMENT_MAX))
        except ValueError:
            raise QkBad("holders") from None
    return Holder(node=node, x=_int(d["x"], "holders", 1, _X_MAX), ok=_bool(d["ok"], "holders"),
                  said_at=None if said is None else Moment(cast(str, said)))


def _done(v: object) -> tuple[str, QKeysDone]:
    key, body = _pair(v, "done")
    d = _obj(body, "done", _DONE)
    op = d["op"]
    if op not in _OPS:
        raise QkBad("done")
    return _str(key, "done", _SECRET_MAX), QKeysDone(
        op=op, ok=_bool(d["ok"], "done"), q_gen=_int(d["q_gen"], "done", 0),
        qf=_str(d["qf"], "done", _PRINT_MAX), first=_bool(d["first"], "done"))


def load(raw: str | None) -> QKeysState | None:
    """Запись из строки состояния; ключа нет — `None`; не по форме — `QkBad`."""
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise QkBad("json") from None
    d = _obj(parsed, "json", _FIELDS)
    rec = QKeysState(
        m_gen=_int(d["m_gen"], "m_gen", 0), t=_int(d["t"], "t", 0, _X_MAX), q_gen=_int(d["q_gen"], "q_gen", 0),
        qf=_str(d["qf"], "qf", _PRINT_MAX), box=_hex(d["box"], "box"),
        points=tuple(_point(p) for p in _list(d["points"], "points", _X_MAX)),
        holders=tuple(_holder(h) for h in _list(d["holders"], "holders", _X_MAX)),
        old_qf=tuple(_str(f, "old_qf", _PRINT_MAX) for f in _list(d["old_qf"], "old_qf", QF_MAX)),
        done=tuple(_done(x) for x in _list(d["done"], "done", QKEYS_DONE_KEEP)))
    if rec.t == 0 and (rec.points or rec.holders or rec.qf or rec.box):
        raise QkBad("t")                                 # снятый многочлен не несёт ни точек, ни ящика
    if tuple(x for x, _ in rec.points) != tuple(h.x for h in rec.holders):
        raise QkBad("holders")                           # держатели — ровно точки записи, в их порядке
    return rec


def dump(rec: QKeysState) -> str:
    """Строка `rsv_qkeys`."""
    holders = [{"node": str(h.node), "x": int(h.x), "ok": bool(h.ok),
                "said_at": None if h.said_at is None else str(h.said_at)} for h in rec.holders]
    done = [[key, {"op": d.op, "ok": bool(d.ok), "q_gen": int(d.q_gen), "qf": str(d.qf), "first": bool(d.first)}]
            for key, d in rec.done]
    return json.dumps({"m_gen": int(rec.m_gen), "t": int(rec.t), "q_gen": int(rec.q_gen), "qf": str(rec.qf),
                       "box": str(rec.box), "points": [[int(x), str(y)] for x, y in rec.points],
                       "holders": holders, "old_qf": [str(f) for f in rec.old_qf], "done": done},
                      separators=(",", ":"), sort_keys=True)


__all__ = ["KEY", "QkBad", "dump", "load"]
