"""store.py — ключ `rsv_dns`: настройка провайдера записи (секрет), итог последней «🧪 Проверить» и исходы действий
автомата `record` по ключу.

Форма — объект JSON: `provider` (обязательно), `token`, `user`, `server`, `checked`, `done` (необязательны: программа
переноса кладёт только провайдера и секрет). Незнакомое поле, не тот тип — `RecordBroken` (разбора прежних форм нет).
Имени записи в ключе нет: оно — настройка `configs`, и смена адреса сервера не оставляет здесь устаревшего имени.

`done` — исходы последних действий (`DONE_KEEP`): повтор действия под тем же ключом после перезапуска агента отдаёт
прежний исход и не зовёт провайдера второй раз. Исходы проб и резолва своего адреса здесь только как память
исполнителя; данными автомата (последняя проба, свой адрес) они становятся в его строке, переходом по исходу.

Удаление пары ключ не трогает: провайдер и токен остаются. Литерал ключа — только здесь.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Final, Literal, cast, get_args

from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.record.model import (ApiFault, DnsChecked, DnsProbed, DnsPutDone, OwnIpGot, PutWhy)
from awgbot.agent.reserve.res.model import DnsFault, Provider
from awgbot.proto.types import Addr4, Moment

KEY: Final = "rsv_dns"
DONE_KEEP: Final = 16                    # исходов действий помнится — последних по порядку исполнения

PROVIDERS: Final[frozenset[str]] = frozenset(get_args(Provider))
_TOP: Final = frozenset(("provider", "token", "user", "server", "checked", "done"))
_CHECKED: Final = frozenset(("ok", "at", "where", "fault", "detail", "addrs", "ttl"))
_PUT: Final = frozenset(("put", "to", "why", "outcome", "fault", "detail", "apply_s"))
_PROBE: Final = frozenset(("probe", "name", "addrs", "ttl", "at", "fault"))
_OWN: Final = frozenset(("own", "host", "ip"))
_DNS_FAULTS: Final[frozenset[str]] = frozenset(get_args(DnsFault))
_API_FAULTS: Final[frozenset[str]] = frozenset(get_args(ApiFault))
_WHY: Final[frozenset[str]] = frozenset(get_args(PutWhy))
_OUTCOMES: Final = frozenset(("ok", "refused", "unknown"))
_WHERE: Final = frozenset(("", "provider", "authoritative"))

Done = DnsPutDone | DnsProbed | OwnIpGot


class RecordBroken(Exception):
    """Ключ `rsv_dns` не по форме (правленная руками база, чужая форма)."""


@dataclass(frozen=True)
class Rec:
    """Запись ключа. `provider` — как записан (не из перечня — читатели считают «вручную»)."""
    provider: str = "manual"
    token: str = ""
    user: str = ""
    server: str = ""
    checked: DnsChecked | None = None
    done: tuple[tuple[str, Done], ...] = ()

    def outcome(self, key: str) -> Done | None:
        return next((o for k, o in self.done if k == key), None)

    def with_done(self, key: str, outcome: Done) -> "Rec":
        kept = tuple((k, o) for k, o in self.done if k != key)
        return replace(self, done=(kept + ((key, outcome),))[-DONE_KEEP:])

    def same_conf(self, other: "Rec") -> bool:
        """Та же настройка провайдера (итог проверки и исходы — не в счёт)."""
        return (self.provider, self.token, self.user, self.server) == \
            (other.provider, other.token, other.user, other.server)


# ── чтение ───────────────────────────────────────────────────────────────────
def _str(v: object) -> str:
    if not isinstance(v, str):
        raise RecordBroken()
    return v


def _int(v: object) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        raise RecordBroken()
    return v


def _obj(v: object, keys: frozenset[str]) -> dict[str, object]:
    if not isinstance(v, dict) or set(v) != keys:
        raise RecordBroken()
    return cast(dict[str, object], v)


def _addrs(v: object) -> tuple[Addr4, ...]:
    if not isinstance(v, list):
        raise RecordBroken()
    return tuple(Addr4(_str(a)) for a in v)


def _member(v: object, allowed: frozenset[str]) -> str:
    s = _str(v)
    if s not in allowed:
        raise RecordBroken()
    return s


def _opt(v: object, allowed: frozenset[str]) -> str | None:
    return None if v is None else _member(v, allowed)


def _checked(v: object) -> DnsChecked | None:
    if v is None:
        return None
    d = _obj(v, _CHECKED)
    if not isinstance(d["ok"], bool):
        raise RecordBroken()
    return DnsChecked(ok=d["ok"], at=Moment(_str(d["at"])),
                      where=cast(Literal["", "provider", "authoritative"], _member(d["where"], _WHERE)),
                      fault=cast(DnsFault | None, _opt(d["fault"], _DNS_FAULTS)), detail=_str(d["detail"]),
                      addrs=_addrs(d["addrs"]), ttl=_int(d["ttl"]))


def _done(v: object) -> Done:
    if not isinstance(v, dict):
        raise RecordBroken()
    if "put" in v:
        d = _obj(v, _PUT)
        return DnsPutDone(to=Addr4(_str(d["to"])), why=cast(PutWhy, _member(d["why"], _WHY)),
                          outcome=cast(Literal["ok", "refused", "unknown"], _member(d["outcome"], _OUTCOMES)),
                          fault=cast(ApiFault | None, _opt(d["fault"], _API_FAULTS)), detail=_str(d["detail"]),
                          apply_s=_int(d["apply_s"]))
    if "probe" in v:
        d = _obj(v, _PROBE)
        return DnsProbed(name=_str(d["name"]), addrs=_addrs(d["addrs"]), ttl=_int(d["ttl"]),
                         at=Moment(_str(d["at"])), fault=cast(DnsFault | None, _opt(d["fault"], _DNS_FAULTS)))
    d = _obj(v, _OWN)
    return OwnIpGot(host=_str(d["host"]), ip=None if d["ip"] is None else Addr4(_str(d["ip"])))


def load(raw: str | None) -> Rec:
    if raw is None:
        return Rec()
    try:
        top = json.loads(raw)
    except ValueError:
        raise RecordBroken() from None
    if not isinstance(top, dict) or "provider" not in top or set(top) - _TOP:
        raise RecordBroken()
    done = top.get("done", [])
    if not isinstance(done, list) or not all(isinstance(p, list) and len(p) == 2 for p in done):
        raise RecordBroken()
    return Rec(provider=_str(top["provider"]), token=_str(top.get("token", "")), user=_str(top.get("user", "")),
               server=_str(top.get("server", "")), checked=_checked(top.get("checked")),
               done=tuple((_str(k), _done(o)) for k, o in done))


# ── запись ───────────────────────────────────────────────────────────────────
def _dump_checked(c: DnsChecked | None) -> dict[str, object] | None:
    if c is None:
        return None
    return {"ok": c.ok, "at": str(c.at), "where": c.where, "fault": c.fault, "detail": c.detail,
            "addrs": list(c.addrs), "ttl": c.ttl}


def _dump_done(o: Done) -> dict[str, object]:
    if isinstance(o, DnsPutDone):
        return {"put": 1, "to": o.to, "why": o.why, "outcome": o.outcome, "fault": o.fault, "detail": o.detail,
                "apply_s": o.apply_s}
    if isinstance(o, DnsProbed):
        return {"probe": 1, "name": o.name, "addrs": list(o.addrs), "ttl": o.ttl, "at": str(o.at), "fault": o.fault}
    return {"own": 1, "host": o.host, "ip": o.ip}


def dump(rec: Rec) -> str:
    return json.dumps({"provider": rec.provider, "token": rec.token, "user": rec.user, "server": rec.server,
                       "checked": _dump_checked(rec.checked), "done": [[k, _dump_done(o)] for k, o in rec.done]},
                      ensure_ascii=False, separators=(",", ":"))


class Store:
    """Ключ через шов состояния: своей транзакции нет — в транзакции вызывающего пишет в неё, вне её — в свою.
    Чтение, правка и запись одной записи разными потоками разводит вызывающий транзакцией с замком записи."""

    def __init__(self, state: State) -> None:
        self._state: Final = state

    def get(self) -> Rec:
        return load(self._state.get(KEY))

    def put(self, rec: Rec) -> None:
        self._state.put(KEY, dump(rec), skip_same=True)


__all__ = ["DONE_KEEP", "Done", "KEY", "PROVIDERS", "Rec", "RecordBroken", "Store", "dump", "load"]
