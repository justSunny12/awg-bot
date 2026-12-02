"""store.py — хранилище модуля gw.mon (ключи `st_gw_mon`).

- `health` — проверки последнего такта или «обновить сейчас» (`model.Health` записью JSON);
- `hardware` — железо и модуль AWG того же замера (`model.Hardware` записью JSON);
- `series:<серия>` — счётчики серии тревоги и «взведено»: `{"hi", "lo", "armed"}`. Счётчики двигает такт,
  «взведено» ставит только действие после доставки (`events.acks`): такт пишет счётчики до выпуска события, а
  исполнение после доставки при выпуске (`Ack.eager`) перечитывает запись и ставит своё поверх.

Чтение незнакомого (код проверки или пояснения, которого этот выпуск не знает) не роняет показ: проверка без
известного кода отбрасывается, пояснение — кодом `unknown`.
"""
from __future__ import annotations

import json
from typing import ContextManager, Final, Mapping, cast, get_args

from awgbot.agent.gw.mon.model import (Check, CheckCode, EgressBy, Group, Hardware, Health, Module, Note, NoteCode,
                                       Power, Series, ThrottleCode, Token)
from awgbot.agent.health.model import Streak
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners
from awgbot.proto.types import Moment

OWNER: Final = "agent.gw.mon"
MODULE: Final = "gw.mon"
HEALTH: Final = "health"
HARDWARE: Final = "hardware"
SERIES: Final = "series:"

_CHECKS: Final = frozenset(get_args(CheckCode))
_NOTES: Final = frozenset(get_args(NoteCode))
_GROUPS: Final = frozenset(get_args(Group))
_BY: Final = frozenset(get_args(EgressBy))
_THROTTLE: Final = frozenset(get_args(ThrottleCode))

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


def health_rec(h: Health) -> Rec:
    return {"checks": [check_rec(c) for c in h.checks], "egress_ok": h.egress_ok, "egress_ms": h.egress_ms,
            "egress_by": h.egress_by, "problems": h.problems, "at": h.at}


def health_of(raw: Mapping[str, object]) -> Health | None:
    """Запись → проверки; `fresh` ставит читающий (по возрасту записи)."""
    at = raw.get("at")
    checks = raw.get("checks")
    if not isinstance(at, str) or not at or not isinstance(checks, list):
        return None
    ok, by = raw.get("egress_ok"), _str(raw.get("egress_by"))
    return Health(fresh=False, checks=tuple(c for c in (check_of(x) for x in checks) if c is not None),
                  egress_ok=ok if isinstance(ok, bool) else None, egress_ms=_nat(raw.get("egress_ms")),
                  egress_by=cast(EgressBy, by) if by in _BY else None, problems=_nat(raw.get("problems")) or 0,
                  at=Moment(at))


# ── железо ───────────────────────────────────────────────────────────────────
def hardware_rec(h: Hardware) -> Rec:
    power = None if h.power is None else {"now": list(h.power.now), "ever": list(h.power.ever)}
    return {"hostname": h.hostname, "temp_mc": h.temp_mc, "power": power, "smart": h.smart,
            "kernels_total": h.kernels_total,
            "kernels_missing": list(h.kernels_missing),
            "module": {"version": h.module.version, "srcversion": h.module.srcversion, "tag": h.module.tag},
            "at": h.at}


def _throttle(v: object) -> tuple[ThrottleCode, ...]:
    if not isinstance(v, list):
        return ()
    return tuple(cast(ThrottleCode, x) for x in v if isinstance(x, str) and x in _THROTTLE)


def _power(v: object) -> Power | None:
    # не словарь (и ключа нет) — «слова нет»: запись иной формы не превращается в «питание в порядке»
    if not isinstance(v, dict):
        return None
    return Power(now=_throttle(v.get("now")), ever=_throttle(v.get("ever")))


def hardware_of(raw: Mapping[str, object]) -> Hardware | None:
    at = raw.get("at")
    if not isinstance(at, str) or not at:
        return None
    mod = raw.get("module")
    m = mod if isinstance(mod, dict) else {}
    smart = raw.get("smart")
    return Hardware(hostname=_str(raw.get("hostname"))[:64], temp_mc=_int(raw.get("temp_mc")),
                    power=_power(raw.get("power")),
                    smart="ok" if smart == "ok" else "fail" if smart == "fail" else None,
                    kernels_total=_nat(raw.get("kernels_total")),
                    kernels_missing=_tokens(raw.get("kernels_missing"))[:16],
                    module=Module(version=_str(m.get("version"))[:64], srcversion=_str(m.get("srcversion"))[:64],
                                  tag=_str(m.get("tag"))[:64]),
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

    def health_put(self, h: Health) -> None:
        self._put(HEALTH, health_rec(h))

    def hardware(self) -> Hardware | None:
        return hardware_of(self._obj(HARDWARE))

    def hardware_put(self, h: Hardware) -> None:
        self._put(HARDWARE, hardware_rec(h))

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


__all__ = ["HARDWARE", "HEALTH", "MODULE", "OWNER", "SERIES", "Store", "check_of", "check_rec", "hardware_of",
           "hardware_rec", "health_of", "health_rec", "note_of", "note_rec", "table_of"]
