"""record.py — запись ключа `rsv_guest_links`: стороны линков шлюзов основы в зоне и исходы действий зоны по ключу.

Одна запись на всё, что зона помнит в базе: параметры сторон (секрет: закрытые ключи сторон и общие ключи шлюзов)
и исходы последних действий автоматов — чтобы повтор действия под тем же ключом после перезапуска агента отдал
прежний исход и не звал службу хоста второй раз. Форма строгая: незнакомое поле при чтении — `RecordBroken`
(разбора прежних форм нет). Литерал ключа — только здесь.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from typing import Final, Literal, cast, get_args

from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.zone.model import ZoneDone, ZoneFailed, ZoneOp

KEY: Final = "rsv_guest_links"
DONE_KEEP: Final = 32                    # исходов действий помнится — последних по порядку исполнения

_OPS: Final = frozenset(get_args(ZoneOp))
_ENDS: Final = frozenset(("refused", "timeout", "host"))
_SIDE: Final = frozenset(("priv", "pub", "port", "cidr", "obf", "gw_pub", "psk"))
_TOP: Final = frozenset(("links", "done"))


class RecordBroken(Exception):
    """Запись `rsv_guest_links` не по форме (руками правленная база, чужая форма): сторон не знаю."""


@dataclass(frozen=True)
class Side:
    """Сторона зоны для линка шлюза основы: свои ключи и порт, /30, параметры протокола, ключи шлюзовой стороны."""
    priv: str
    pub: str
    port: int
    cidr: str
    obf: tuple[tuple[str, str], ...]
    gw_pub: str
    psk: str


Outcome = ZoneDone | ZoneFailed


@dataclass(frozen=True)
class Rec:
    links: dict[int, Side] = field(default_factory=dict)
    done: tuple[tuple[str, Outcome], ...] = ()

    def outcome(self, key: str) -> Outcome | None:
        return next((o for k, o in self.done if k == key), None)

    def with_done(self, key: str, outcome: Outcome) -> "Rec":
        kept = tuple((k, o) for k, o in self.done if k != key)
        return Rec(dict(self.links), (kept + ((key, outcome),))[-DONE_KEEP:])

    def with_links(self, links: dict[int, Side]) -> "Rec":
        return Rec(dict(links), self.done)


def _obj(v: object, keys: frozenset[str]) -> dict[str, object]:
    if not isinstance(v, dict) or set(v) != keys:
        raise RecordBroken()
    return cast(dict[str, object], v)


def _str(v: object) -> str:
    if not isinstance(v, str):
        raise RecordBroken()
    return v


def _int(v: object) -> int:
    if not isinstance(v, int) or isinstance(v, bool):
        raise RecordBroken()
    return v


def _side(v: object) -> Side:
    d = _obj(v, _SIDE)
    obf = d["obf"]
    if not isinstance(obf, list) or not all(isinstance(p, list) and len(p) == 2 for p in obf):
        raise RecordBroken()
    return Side(_str(d["priv"]), _str(d["pub"]), _int(d["port"]), _str(d["cidr"]),
                tuple((_str(k), _str(val)) for k, val in obf), _str(d["gw_pub"]), _str(d["psk"]))


def _outcome(v: object) -> Outcome:
    if not isinstance(v, dict):
        raise RecordBroken()
    if "ok" in v:
        d = _obj(v, frozenset(("ok", "warns")))
        warns = d["warns"]
        if d["ok"] not in _OPS or not isinstance(warns, list):
            raise RecordBroken()
        return ZoneDone(cast(ZoneOp, d["ok"]), tuple(_str(w) for w in warns))
    d = _obj(v, frozenset(("failed", "end", "code", "why", "detail")))
    if d["failed"] not in _OPS or d["end"] not in _ENDS:
        raise RecordBroken()
    return ZoneFailed(cast(ZoneOp, d["failed"]), cast(Literal["refused", "timeout", "host"], d["end"]),
                      _str(d["code"]), _str(d["why"]), _str(d["detail"]))


def load(raw: str | None) -> Rec:
    if raw is None:
        return Rec()
    try:
        top = _obj(json.loads(raw), _TOP)
    except ValueError:
        raise RecordBroken() from None
    links = top["links"]
    done = top["done"]
    if not isinstance(links, dict):
        raise RecordBroken()
    if not isinstance(done, list) or not all(isinstance(p, list) and len(p) == 2 for p in done):
        raise RecordBroken()
    out: dict[int, Side] = {}
    for slot, side in links.items():
        if not isinstance(slot, str) or not slot.isdigit() or not 1 <= int(slot) <= 253:
            raise RecordBroken()
        out[int(slot)] = _side(side)
    return Rec(out, tuple((_str(k), _outcome(o)) for k, o in done))


def _dump_outcome(o: Outcome) -> dict[str, object]:
    if isinstance(o, ZoneDone):
        return {"ok": o.op, "warns": list(o.warns)}
    return {"failed": o.op, "end": o.end, "code": o.code, "why": o.why, "detail": o.detail}


def dump(rec: Rec) -> str:
    links = {str(slot): {"priv": s.priv, "pub": s.pub, "port": s.port, "cidr": s.cidr,
                         "obf": [[k, v] for k, v in s.obf], "gw_pub": s.gw_pub, "psk": s.psk}
             for slot, s in sorted(rec.links.items())}
    return json.dumps({"links": links, "done": [[k, _dump_outcome(o)] for k, o in rec.done]}, ensure_ascii=False,
                      separators=(",", ":"))


class Store:
    """Запись под замком процесса: стороны и исходы действий меняют сессия (слово `slots`) и исполнитель действий
    (пул движка) — чтение, правка и запись одной записи не перемешиваются. Своей транзакции нет: шов состояния пишет
    в транзакцию вызывающего, а вне её — в свою."""

    def __init__(self, state: State) -> None:
        self._state: Final = state
        self.lock: Final = threading.RLock()

    def get(self) -> Rec:
        return load(self._state.get(KEY))

    def put(self, rec: Rec) -> None:
        self._state.put(KEY, dump(rec), skip_same=True)

    def drop(self) -> None:
        self._state.delete(KEY)


__all__ = ["DONE_KEEP", "KEY", "Outcome", "Rec", "RecordBroken", "Side", "Store", "dump", "load"]
