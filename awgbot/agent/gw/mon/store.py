"""store.py — хранилище модуля gw.mon (ключи `st_gw_mon`).

- `health` — проверки последнего такта или «обновить сейчас» (`model.Health` записью JSON). Запись переписывается,
  только когда замер отличается чем-то кроме момента `at`: в покое шлюз не пишет на карту памяти каждый такт. Поэтому
  `at` записи — момент последней записи, а не последнего замера; замер целиком (с моментом и пояснением проверки
  `egress` — чем доказан выход наружу, мс пробы) помнит процесс (`ctx.Mem.last`). Пояснение `egress` в запись не
  идёт: способ доказательства и мс меняются от такта к такту при том же вердикте;
- `series:<серия>` — счётчики серии тревоги и «взведено»: `{"hi", "lo", "armed"}`. Счётчики двигает такт,
  «взведено» ставит только действие после доставки (`events.acks`): такт пишет счётчики до выпуска события, а
  исполнение после доставки при выпуске (`Ack.eager`) перечитывает запись и ставит своё поверх.

Чтение незнакомого (код проверки или пояснения, которого этот выпуск не знает) не роняет показ: проверка без
известного кода отбрасывается, пояснение — кодом `unknown`.
"""
from __future__ import annotations

import json
from dataclasses import replace
from typing import ContextManager, Final, Mapping, cast, get_args

from awgbot.agent.gw.mon.model import Check, CheckCode, Group, Health, Note, NoteCode, Series, Token
from awgbot.agent.health.model import Streak
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners
from awgbot.proto.types import Moment

OWNER: Final = "agent.gw.mon"
MODULE: Final = "gw.mon"
HEALTH: Final = "health"
SERIES: Final = "series:"

_CHECKS: Final = frozenset(get_args(CheckCode))
_NOTES: Final = frozenset(get_args(NoteCode))
_GROUPS: Final = frozenset(get_args(Group))

Rec = dict[str, object]


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


def _int(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _nat(v: object) -> int | None:
    n = _int(v)
    return n if n is not None and n >= 0 else None


def _str(v: object) -> str:
    return v if isinstance(v, str) else ""


def _tokens(v: object) -> tuple[Token, ...]:
    return tuple(str(x)[:64] for x in v if isinstance(x, str)) if isinstance(v, list) else ()


# ── проверки ─────────────────────────────────────────────────────────────────
def note_rec(n: Note) -> Rec:
    return {"code": n.code, "names": list(n.names), "number": n.number, "since": n.since}


def note_of(raw: object) -> Note | None:
    if not isinstance(raw, dict):
        return None
    code = _str(raw.get("code"))
    since = raw.get("since")
    return Note(code=cast(NoteCode, code) if code in _NOTES else "unknown", names=_tokens(raw.get("names")),
                number=_int(raw.get("number")), since=Moment(since) if isinstance(since, str) and since else None)


def check_rec(c: Check) -> Rec:
    return {"code": c.code, "ok": c.ok, "group": c.group, "off": c.off, "heal": c.heal,
            "note": None if c.note is None else note_rec(c.note)}


def check_of(raw: object) -> Check | None:
    if not isinstance(raw, dict):
        return None
    code, group, ok = _str(raw.get("code")), _str(raw.get("group")), raw.get("ok")
    if code not in _CHECKS or group not in _GROUPS:
        return None
    return Check(code=cast(CheckCode, code), ok=ok if isinstance(ok, bool) else None, group=cast(Group, group),
                 off=raw.get("off") is True, heal=raw.get("heal") is True, note=note_of(raw.get("note")))


def _kept(c: Check) -> Check:
    return replace(c, note=None) if c.code == "egress" else c


def health_rec(h: Health) -> Rec:
    return {"checks": [check_rec(_kept(c)) for c in h.checks], "egress_ok": h.egress_ok, "problems": h.problems,
            "at": h.at}


def _same(a: Mapping[str, object], b: Mapping[str, object]) -> bool:
    """Записи замера равны во всём, кроме момента."""
    return {k: v for k, v in a.items() if k != "at"} == {k: v for k, v in b.items() if k != "at"}


def health_of(raw: Mapping[str, object]) -> Health | None:
    """Запись → проверки; `fresh` ставит читающий (по возрасту записи)."""
    at = raw.get("at")
    checks = raw.get("checks")
    if not isinstance(at, str) or not at or not isinstance(checks, list):
        return None
    ok = raw.get("egress_ok")
    return Health(fresh=False, checks=tuple(c for c in (check_of(x) for x in checks) if c is not None),
                  egress_ok=ok if isinstance(ok, bool) else None, problems=_nat(raw.get("problems")) or 0,
                  at=Moment(at))


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def _obj(self, key: str) -> Rec:
        with self._kernel.snapshot():
            raw = self._state.get(key) or ""
        try:
            got = json.loads(raw) if raw else {}
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def _put(self, key: str, rec: Mapping[str, object]) -> None:
        self._state.put(key, json.dumps(dict(rec), ensure_ascii=False, sort_keys=True), skip_same=True)

    # ── последний замер ──────────────────────────────────────────────────────
    def health(self) -> Health | None:
        return health_of(self._obj(HEALTH))

    def health_put(self, h: Health) -> bool:
        """Записать замер, если он отличается от лежащего чем-то кроме момента; ответ — записан ли. Читается и
        пишется в транзакции вызывающего."""
        rec = health_rec(h)
        if _same(self._obj(HEALTH), json.loads(json.dumps(rec))):
            return False
        self._put(HEALTH, rec)
        return True

    # ── серии ────────────────────────────────────────────────────────────────
    def series(self, s: Series) -> tuple[Streak, bool]:
        """Счётчики серии и «взведено». Читается в транзакции вызывающего (на её соединении)."""
        raw = self._obj(SERIES + s)
        return Streak(hi=_nat(raw.get("hi")) or 0, lo=_nat(raw.get("lo")) or 0), raw.get("armed") is True

    def series_put(self, s: Series, streak: Streak) -> None:
        """Счётчики серии; «взведено» — как лежит сейчас (его пишет только доставка)."""
        _, armed = self.series(s)
        self._put(SERIES + s, {"hi": streak.hi, "lo": streak.lo, "armed": armed})

    def armed_put(self, s: Series, armed: bool) -> None:
        streak, _ = self.series(s)
        self._put(SERIES + s, {"hi": streak.hi, "lo": streak.lo, "armed": armed})


__all__ = ["HEALTH", "MODULE", "OWNER", "SERIES", "Store", "check_of", "check_rec", "health_of", "health_rec",
           "note_of", "note_rec", "table_of"]
