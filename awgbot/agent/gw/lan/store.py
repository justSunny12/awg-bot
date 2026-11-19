"""store.py — хранилище модуля gw.lan (ключи `st_gw_lan`).

- `seen` — VPN-транзит по последнему такту (`Transit` записью JSON; нет — транзит выключен или такта не было;
  непрочитанный счётчик — `null`);
- `counters` — счётчики пакетов с роутера прошлого такта и когда они последний раз росли: `{"lan", "dns",
  "lan_at", "dns_at"}`; пишется только при изменении;
- `lists_fails` — провалы своей задачи списков подряд и последняя причина: `{"n", "why", "detail"}`;
- `feeds` — фиды из канала: отпечаток применённых (`hash`), последний контакт канала по фидам (`at`, от него
  отсчитывается запас «своя задача молчит») и момент, когда сервер подтвердил, что фиды шлюза совпадают с его
  свежей сверкой (`confirmed`, — для даты «обновлено»).
"""
from __future__ import annotations

import json
from typing import ContextManager, Final, Mapping

from awgbot.agent.gw.lan.model import Transit
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners
from awgbot.proto.types import Addr4, IfName, Moment, Net4

OWNER: Final = "agent.gw.lan"
MODULE: Final = "gw.lan"
SEEN: Final = "seen"
COUNTERS: Final = "counters"
LISTS_FAILS: Final = "lists_fails"
FEEDS: Final = "feeds"

Rec = dict[str, object]


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


def _opt(v: object) -> str | None:
    return str(v) if isinstance(v, str) and v else None


def _count(v: object) -> int | None:
    """Счётчик записи; не записан (служба хоста на том такте его не отдала) — `None`, а не ноль."""
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def transit_of(raw: Mapping[str, object]) -> Transit | None:
    at = _opt(raw.get("at"))
    if at is None:
        return None
    iface, addr, subnet = _opt(raw.get("iface")), _opt(raw.get("addr")), _opt(raw.get("subnet"))
    resolver, uplink, upd = _opt(raw.get("resolver")), _opt(raw.get("uplink")), _opt(raw.get("updated_at"))
    return Transit(iface=None if iface is None else IfName(iface), addr=None if addr is None else Addr4(addr),
                   subnet=None if subnet is None else Net4(subnet),
                   resolver=None if resolver is None else Addr4(resolver),
                   uplink=None if uplink is None else IfName(uplink), domains=_count(raw.get("domains")),
                   nets=_count(raw.get("nets")), updated_at=None if upd is None else Moment(upd),
                   lan_pkts=_count(raw.get("lan_pkts")), at=Moment(at))


def transit_rec(t: Transit) -> Rec:
    return {"iface": t.iface, "addr": t.addr, "subnet": t.subnet, "resolver": t.resolver, "uplink": t.uplink,
            "domains": t.domains, "nets": t.nets, "updated_at": t.updated_at, "lan_pkts": t.lan_pkts, "at": t.at}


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

    def _put(self, key: str, rec: Mapping[str, object] | None) -> None:
        self._state.put(key, json.dumps(dict(rec), ensure_ascii=False, sort_keys=True) if rec else "",
                        skip_same=True)

    # ── транзит последнего такта ─────────────────────────────────────────────
    def seen(self) -> Transit | None:
        return transit_of(self._obj(SEEN))

    def seen_put(self, t: Transit | None) -> None:
        self._put(SEEN, None if t is None else transit_rec(t))

    # ── счётчики с роутера ───────────────────────────────────────────────────
    def counters(self) -> Rec:
        return self._obj(COUNTERS)

    def counters_put(self, rec: Mapping[str, object]) -> None:
        self._put(COUNTERS, rec)

    # ── провалы своей задачи ─────────────────────────────────────────────────
    def fails(self) -> Rec:
        return self._obj(LISTS_FAILS)

    def fails_put(self, rec: Mapping[str, object]) -> None:
        self._put(LISTS_FAILS, rec)

    # ── фиды из канала ───────────────────────────────────────────────────────
    def feeds(self) -> Rec:
        return self._obj(FEEDS)

    def feeds_put(self, rec: Mapping[str, object]) -> None:
        self._put(FEEDS, rec)


__all__ = ["COUNTERS", "FEEDS", "LISTS_FAILS", "MODULE", "OWNER", "SEEN", "Store", "table_of", "transit_of",
           "transit_rec"]
