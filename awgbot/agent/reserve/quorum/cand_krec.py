"""cand_krec.py — запись ключей линии второй стороны в состоянии (`rsv_qkeys_in`): форма и строгий разбор.

Одна строка JSON (ключи по алфавиту, без пробелов): последние принятые ключи её линии (`cur`) и ключи прежнего
поколения `M` (`prev`; нет — `null`). Поля поколения — поля `cand_model.PeerKeys`: линия (`l`), поколение и отпечаток
`M` (`m_gen`, `mf`), поколение прямой кода (`c_gen`), точка этого сервера на ней и ящик кода (`cy`, `cbox`), когда
принято (`at`), часть многочлена (`q_gen`, `thr`, `qf`, `y`, `qbox` — вся либо нулями и пустыми строками; порог
части — не меньше двух).

Запись — секрет и в копию не идёт: её потеря — повтор слова `qkeys` второй стороной, а не отказ. Поэтому разбор
строгий и прежних форм нет: незнакомое или пропавшее поле, значение не того вида, число вне пределов типа —
`KrecBad`; в его тексте только имя поля, значений нет. Литерал имени ключа — только здесь.
"""
from __future__ import annotations

import json
from typing import Final, cast

from awgbot.agent.reserve.quorum.cand_model import PeerKeys, PeerKeysState
from awgbot.proto.types import SHAPES, Moment

KEY: Final = "rsv_qkeys_in"

_REC: Final = frozenset({"cur", "prev"})
_GEN: Final = frozenset({"l", "m_gen", "mf", "c_gen", "cy", "cbox", "at", "q_gen", "thr", "qf", "y", "qbox"})
_SIDES: Final = ("a", "b")
_THR_MAX: Final = 255                        # пределы — типов `cand_model.PeerKeys`
_PRINT_MAX: Final = 16
_SECRET_MAX: Final = 256


class KrecBad(Exception):
    """Запись не по форме; `field` — имя поля (значений в тексте нет: запись — секрет)."""

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field: Final = field


def _int(v: object, field: str, hi: int | None = None) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < 0 or (hi is not None and v > hi):
        raise KrecBad(field)
    return v


def _str(v: object, field: str, limit: int) -> str:
    if not isinstance(v, str) or len(v) > limit:
        raise KrecBad(field)
    return v


def _hex(v: object, field: str) -> str:
    s = _str(v, field, _SECRET_MAX)
    try:
        bytes.fromhex(s)
    except ValueError:
        raise KrecBad(field) from None
    return s


def _obj(v: object, field: str, keys: frozenset[str]) -> dict[str, object]:
    if not isinstance(v, dict) or set(v) != keys:
        raise KrecBad(field)
    return cast(dict[str, object], v)


def _gen(v: object, who: str) -> PeerKeys:
    d = _obj(v, who, _GEN)

    def name(field: str) -> str:
        return f"{who}.{field}"

    side = d["l"]
    if side not in _SIDES:
        raise KrecBad(name("l"))
    at = d["at"]
    # форма момента одна на проект: разбор ISO шире неё (дата без времени, момент без пояса, слитная запись)
    if not isinstance(at, str) or not SHAPES[Moment](at):
        raise KrecBad(name("at"))
    rec = PeerKeys(
        l=side, m_gen=_int(d["m_gen"], name("m_gen")), mf=_str(d["mf"], name("mf"), _PRINT_MAX),
        c_gen=_int(d["c_gen"], name("c_gen")), cy=_hex(d["cy"], name("cy")), cbox=_hex(d["cbox"], name("cbox")),
        at=Moment(at), q_gen=_int(d["q_gen"], name("q_gen")), thr=_int(d["thr"], name("thr"), _THR_MAX),
        qf=_str(d["qf"], name("qf"), _PRINT_MAX), y=_hex(d["y"], name("y")), qbox=_hex(d["qbox"], name("qbox")))
    # без точки и ящика кода поколение не открывает ничего: такое слово не принимается, значит и записи такой нет
    for field, secret in (("cy", rec.cy), ("cbox", rec.cbox)):
        if not secret:
            raise KrecBad(name(field))
    # порог — ноль (части многочлена нет) либо от двух: меньшего лидер не выдаёт, и вход процесса его не берёт
    if rec.thr == 1:
        raise KrecBad(name("thr"))
    # часть многочлена — вся либо никакая: половина открыла бы пакет чужим порогом или не открыла бы вовсе
    poly: tuple[tuple[str, bool], ...] = (("q_gen", rec.q_gen > 0), ("thr", rec.thr > 0), ("qf", bool(rec.qf)),
                                          ("y", bool(rec.y)), ("qbox", bool(rec.qbox)))
    if any(there for _, there in poly):
        for field, there in poly:
            if not there:
                raise KrecBad(name(field))
    return rec


def load(raw: str | None) -> PeerKeysState | None:
    """Запись из строки состояния; ключа нет — `None`; не по форме — `KrecBad`."""
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise KrecBad("json") from None
    d = _obj(parsed, "json", _REC)
    cur = _gen(d["cur"], "cur")
    prev = None if d["prev"] is None else _gen(d["prev"], "prev")
    if prev is not None and prev.l != cur.l:
        raise KrecBad("prev.l")                          # оба поколения — одной линии: её
    return PeerKeysState(cur=cur, prev=prev)


def _dict(k: PeerKeys) -> dict[str, object]:
    return {"l": str(k.l), "m_gen": int(k.m_gen), "mf": str(k.mf), "c_gen": int(k.c_gen), "cy": str(k.cy),
            "cbox": str(k.cbox), "at": str(k.at), "q_gen": int(k.q_gen), "thr": int(k.thr), "qf": str(k.qf),
            "y": str(k.y), "qbox": str(k.qbox)}


def dump(rec: PeerKeysState) -> str:
    """Строка `rsv_qkeys_in`."""
    return json.dumps({"cur": _dict(rec.cur), "prev": None if rec.prev is None else _dict(rec.prev)},
                      separators=(",", ":"), sort_keys=True)


__all__ = ["KEY", "KrecBad", "dump", "load"]
