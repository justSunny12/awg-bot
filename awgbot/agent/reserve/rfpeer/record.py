"""record.py — отметка `rsv_rfpeer`: согласие давать шлюзы (с какого момента так), есть ли слот «шлюзы второго
сервера», эпизод моего пользования им, сказанная пропажа слота и эпизод пользования второй стороны моими шлюзами
(база счётчиков транзита и накопленное).

Форма строгая: незнакомое поле при чтении — `RecordBroken` (разбора прежних форм нет). Литерал ключа — только здесь.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final, cast, get_args

from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.rfpeer.model import LostWhy, OfferWhy

KEY: Final = "rsv_rfpeer"

_WHY: Final = frozenset(get_args(OfferWhy))
_LOST: Final = frozenset(get_args(LostWhy))


class RecordBroken(Exception):
    """Отметка `rsv_rfpeer` не по форме."""


@dataclass(frozen=True)
class Offered:
    on: bool
    why: OfferWhy | None
    since: str


@dataclass(frozen=True)
class Lost:
    at: str
    why: LostWhy


@dataclass(frozen=True)
class Counters:
    """Показания счётчиков транзита (байт к линкам слотов и обратно) и поколение таблицы учёта; пусто — таблицы нет."""
    up: int
    dn: int
    gen: str


@dataclass(frozen=True)
class PeerUse:
    """Эпизод второй стороны: с какого момента (её слово), база счётчиков и накопленное до неё."""
    since: str
    base: Counters
    acc_up: int = 0
    acc_dn: int = 0


@dataclass(frozen=True)
class Rec:
    offer: Offered | None = None
    slot: bool = False
    use: str | None = None
    lost: Lost | None = None
    peer_use: PeerUse | None = None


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


def _counters(v: object) -> Counters:
    d = _obj(v, frozenset(("up", "dn", "gen")))
    return Counters(_int(d["up"]), _int(d["dn"]), _str(d["gen"]))


def load(raw: str | None) -> Rec:
    if raw is None:
        return Rec()
    try:
        d = _obj(json.loads(raw), frozenset(("offer", "slot", "use", "lost", "peer_use")))
    except ValueError:
        raise RecordBroken() from None
    offer = lost = peer_use = None
    if d["offer"] is not None:
        o = _obj(d["offer"], frozenset(("on", "why", "since")))
        if not isinstance(o["on"], bool) or (o["why"] is not None and o["why"] not in _WHY):
            raise RecordBroken()
        offer = Offered(o["on"], cast(OfferWhy | None, o["why"]), _str(o["since"]))
    if d["lost"] is not None:
        lo = _obj(d["lost"], frozenset(("at", "why")))
        if lo["why"] not in _LOST:
            raise RecordBroken()
        lost = Lost(_str(lo["at"]), cast(LostWhy, lo["why"]))
    if d["peer_use"] is not None:
        p = _obj(d["peer_use"], frozenset(("since", "base", "acc_up", "acc_dn")))
        peer_use = PeerUse(_str(p["since"]), _counters(p["base"]), _int(p["acc_up"]), _int(p["acc_dn"]))
    if not isinstance(d["slot"], bool):
        raise RecordBroken()
    use = None if d["use"] is None else _str(d["use"])
    return Rec(offer, d["slot"], use, lost, peer_use)


def dump(rec: Rec) -> str:
    o, lo, p = rec.offer, rec.lost, rec.peer_use
    return json.dumps({
        "offer": None if o is None else {"on": o.on, "why": o.why, "since": o.since},
        "slot": rec.slot,
        "use": rec.use,
        "lost": None if lo is None else {"at": lo.at, "why": lo.why},
        "peer_use": None if p is None else {"since": p.since, "base": {"up": p.base.up, "dn": p.base.dn,
                                                                       "gen": p.base.gen},
                                            "acc_up": p.acc_up, "acc_dn": p.acc_dn},
    }, separators=(",", ":"))


class Store:
    """Отметка в шве состояния; своей транзакции нет (пишет в транзакцию вызывающего, вне её — в свою)."""

    def __init__(self, state: State) -> None:
        self._state: Final = state

    def get(self) -> Rec:
        return load(self._state.get(KEY))

    def put(self, rec: Rec) -> None:
        self._state.put(KEY, dump(rec), skip_same=True)

    def drop(self) -> None:
        self._state.delete(KEY)


__all__ = ["Counters", "KEY", "Lost", "Offered", "PeerUse", "Rec", "RecordBroken", "Store", "dump", "load"]
