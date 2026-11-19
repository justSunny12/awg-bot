"""record.py — запись ключа состояния `rsv_keys`: форма и строгий разбор.

Одна строка JSON на сервер. Свои ключи переезда (`m`, `k`, прямая кода `mc`/`ma`, ящик кода `cbox`) и их
поколения; момент показа кода; отметка `Exposure` основы; на стороне резерва — какие поколения ключа второй
стороны мне известны мимо её `K` (`seen`); исходы последних действий автоматов по ключу идемпотентности (`done`).
Ключ `rsv_keys` — единственный литерал имени здесь.

Прежних форм нет: незнакомое поле или значение не того вида — отказ `KeysError("store")`, а не «как раньше».
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Final, Literal, cast

from awgbot.agent.reserve.pair.keys.model import (ExposedBy, Exposure, Gen, GenWhy, Gens, K_LEN, KeysDone, KeysError,
                                                  M_LEN)
from awgbot.proto.types import Moment

KEY: Final = "rsv_keys"
DONE_KEEP: Final = 32                        # исходов действий по ключу идемпотентности — последние столько

_BYS: Final = ("share", "code")
_WHYS: Final = ("pairing", "renewed", "gateway_removed", "gateway_replaced", "foreign_open", "restored")
_OPS: Final = ("renew", "new_k", "foreign", "exposed")
_FIELDS: Final = frozenset({"m", "m_gen", "k", "k_gen", "c_gen", "mc", "ma", "cbox", "shown", "exp", "seen", "done"})


@dataclass(frozen=True)
class Rec:
    """Разобранная запись. Ключей нет — `m` пусто (поколения 0)."""
    m: bytes = b""
    m_gen: Gen = 0
    k: bytes = b""
    k_gen: Gen = 0
    c_gen: Gen = 0
    mc: bytes = b""
    ma: bytes = b""
    cbox: bytes = b""
    shown: Moment | None = None
    exp: Exposure | None = None
    seen_share: Gen = 0
    seen_code: Gen = 0
    done: tuple[tuple[str, KeysDone], ...] = ()

    @property
    def has(self) -> bool:
        return len(self.m) == M_LEN and len(self.k) == K_LEN

    def outcome(self, key: str) -> KeysDone | None:
        for k, done in self.done:
            if k == key:
                return done
        return None

    def with_done(self, key: str, done: KeysDone) -> Rec:
        return replace(self, done=(*self.done, (key, done))[-DONE_KEEP:])


def _bad() -> KeysError:
    return KeysError("store")


def _hex(v: object, n: int | None) -> bytes:
    if not isinstance(v, str):
        raise _bad()
    try:
        b = bytes.fromhex(v)
    except ValueError:
        raise _bad() from None
    if n is not None and b and len(b) != n:
        raise _bad()
    return b


def _int(v: object) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        raise _bad()
    return v


def _str(v: object) -> str:
    if not isinstance(v, str):
        raise _bad()
    return v


def _obj(v: object, keys: frozenset[str]) -> dict[str, object]:
    if not isinstance(v, dict) or not set(v) <= keys:
        raise _bad()
    return cast(dict[str, object], v)


def _gens(v: object) -> Gens:
    d = _obj(v, frozenset({"m", "k", "mf", "code"}))
    return Gens(m=_int(d.get("m", 0)), k=_int(d.get("k", 0)), mf=_str(d.get("mf", "")), code=_int(d.get("code", 0)))


def _done(v: object) -> tuple[str, KeysDone]:
    if not isinstance(v, list) or len(v) != 2:
        raise _bad()
    d = _obj(v[1], frozenset({"op", "renewed", "gens"}))
    op = _str(d.get("op"))
    if op not in _OPS or not isinstance(d.get("renewed"), bool):
        raise _bad()
    return _str(v[0]), KeysDone(op=cast(Literal["renew", "new_k", "foreign", "exposed"], op),
                                renewed=bool(d["renewed"]), gens=_gens(d.get("gens")))


def _exp(v: object) -> Exposure | None:
    if v is None:
        return None
    d = _obj(v, frozenset({"by", "why", "gen", "at"}))
    by, why = _str(d.get("by")), _str(d.get("why"))
    if by not in _BYS or why not in _WHYS:
        raise _bad()
    return Exposure(by=cast(ExposedBy, by), why=cast(GenWhy, why), gen=_int(d.get("gen")),
                    at=Moment(_str(d.get("at"))))


def load(raw: str | None) -> Rec:
    """Запись из строки состояния; нет — пустая."""
    if raw is None or raw == "":
        return Rec()
    try:
        d = json.loads(raw)
    except ValueError:
        raise _bad() from None
    d = _obj(d, _FIELDS)
    seen = _obj(d.get("seen", {}), frozenset(_BYS))
    shown = d.get("shown")
    done = d.get("done", [])
    if not isinstance(done, list):
        raise _bad()
    return Rec(m=_hex(d.get("m", ""), M_LEN), m_gen=_int(d.get("m_gen", 0)), k=_hex(d.get("k", ""), K_LEN),
               k_gen=_int(d.get("k_gen", 0)), c_gen=_int(d.get("c_gen", 0)), mc=_hex(d.get("mc", ""), M_LEN),
               ma=_hex(d.get("ma", ""), M_LEN), cbox=_hex(d.get("cbox", ""), None),
               shown=None if shown is None else Moment(_str(shown)), exp=_exp(d.get("exp")),
               seen_share=_int(seen.get("share", 0)), seen_code=_int(seen.get("code", 0)),
               done=tuple(_done(x) for x in done))


def dump(rec: Rec) -> str:
    exp = None if rec.exp is None else {"by": rec.exp.by, "why": rec.exp.why, "gen": int(rec.exp.gen),
                                        "at": str(rec.exp.at)}
    seen = {k: v for k, v in (("share", int(rec.seen_share)), ("code", int(rec.seen_code))) if v}
    done = [[key, {"op": d.op, "renewed": bool(d.renewed),
                   "gens": {"m": int(d.gens.m), "k": int(d.gens.k), "mf": str(d.gens.mf), "code": int(d.gens.code)}}]
            for key, d in rec.done]
    return json.dumps({"m": rec.m.hex(), "m_gen": int(rec.m_gen), "k": rec.k.hex(), "k_gen": int(rec.k_gen),
                       "c_gen": int(rec.c_gen), "mc": rec.mc.hex(), "ma": rec.ma.hex(), "cbox": rec.cbox.hex(),
                       "shown": rec.shown, "exp": exp, "seen": seen, "done": done},
                      separators=(",", ":"), sort_keys=True)


__all__ = ["DONE_KEEP", "KEY", "Rec", "dump", "load"]
