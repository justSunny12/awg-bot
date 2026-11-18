"""_pool.py — сети Telegram: пул адресов, с которых Telegram доставляет сообщения на адрес приёма.

Пул = ядро ∪ выученное. Ядро — документированные диапазоны Bot API (`_ranges.CORE`), всегда.
Выученное — префикс анонса любой AS Telegram (`reserve.tg_pool_asns`), с адреса из которого стучались
в порт приёма (`_learn`), и который сейчас анонсируется. Анонсы — раз в `tg_pool_hours` ± 40 %,
только пока есть пара; источник недоступен — пул не меняется, кэш анонсов по AS живёт в состоянии
модуля. Администратору — один раз на расхождение: часть ядра больше не анонсируется (страница Bot API
могла устареть); анонсы не обновлялись дольше `tg_pool_stale_days`; и отбой, когда обновились.

Застой до первого удачного обновления считается от первой неудачи (свежая пара — не «давно»); пары
нет — отметка первой неудачи снимается: у новой пары без единого удачного обновления застой начался бы
с неудачи прежней.
"""
from __future__ import annotations

import functools
import ipaddress
import logging
from datetime import datetime, timedelta
from typing import Callable, Final, Iterable

from awgbot.agent.channels.telegram import _ranges
from awgbot.agent.channels.telegram._net import Net
from awgbot.agent.channels.telegram.api import Pair
from awgbot.agent.channels.telegram.model import (POOL_ASNS, POOL_HOURS, POOL_STALE_DAYS, POOL_URL, Networks, Pool,
                                                  PoolError)
from awgbot.agent.channels.telegram.store import POOL, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.wiring import Bind
from awgbot.common import backoff
from awgbot.proto.events import evt_channel_pool_core_lost, evt_channel_pool_ok, evt_channel_pool_stale
from awgbot.proto.types import Moment, Net4

log = logging.getLogger("awgbot.agent.telegram")

FIRST_S: Final = 60                     # первое обновление после старта без кэша — скоро
CACHED_S: Final = 600                   # с кэшем — не сразу
UNKNOWN_GAP: Final = timedelta(minutes=30)   # внеплановое обновление по незнакомому адресу — не чаще
LEARNED_MAX: Final = 256
CORE_MAX: Final = 64


def narrowest(addr: str, prefixes: Iterable[str]) -> str:
    """Самый узкий префикс из перечня, содержащий адрес; пусто — нет."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return ""
    best: ipaddress.IPv4Network | ipaddress.IPv6Network | None = None
    for p in prefixes:
        try:
            net = ipaddress.ip_network(p, strict=False)
        except ValueError:
            continue
        if ip in net and (best is None or net.prefixlen > best.prefixlen):
            best = net
    return str(best) if best is not None else ""


def core_lost(core: Iterable[str], announced: Iterable[str]) -> list[str]:
    """Префиксы ядра, которые НЕ покрыты анонсами целиком (вложенность, а не пересечение)."""
    nets = []
    for p in announced:
        try:
            nets.append(ipaddress.ip_network(p, strict=False))
        except ValueError:
            pass
    lost = []
    for c in core:
        cn = ipaddress.IPv4Network(c, strict=False)
        if any(cn.subnet_of(n) for n in nets if isinstance(n, ipaddress.IPv4Network)):
            continue
        inner = [n for n in nets if isinstance(n, ipaddress.IPv4Network) and n.subnet_of(cn)]
        covered = sum(n.num_addresses for n in ipaddress.collapse_addresses(inner))
        if covered < cn.num_addresses:
            lost.append(str(cn))
    return lost


def learned_of(data: dict[str, object]) -> list[dict[str, object]]:
    raw = data.get("learned")
    return [x for x in raw if isinstance(x, dict) and isinstance(x.get("prefix"), str)] if isinstance(raw, list) else []


def announced_of(data: dict[str, object]) -> dict[str, list[str]]:
    raw = data.get("announced")
    if not isinstance(raw, dict):
        return {}
    return {str(a): [str(p) for p in ps] for a, ps in raw.items() if isinstance(ps, list)}


class Pools:
    """Анонсы и состояние пула; выучивание по стуку — `_learn` над тем же хранилищем."""

    def __init__(self, *, store: Store, conf: Conf, clock: Clock, events: Emitter, net: Net, pair: Bind[Pair],
                 jitter: Callable[[float], float] = backoff.jitter) -> None:
        self._store: Final = store
        self._conf: Final = conf
        self._clock: Final = clock
        self._events: Final = events
        self._net: Final = net
        self._pair: Final = pair
        self._jitter: Final = jitter
        self._next: datetime | None = None
        self._refresh = False
        self._unknown_at: datetime | None = None

    # ── чтения ───────────────────────────────────────────────────────────────

    def networks(self) -> Networks:
        learned = tuple(dict.fromkeys(Net4(str(x["prefix"])) for x in learned_of(self._store.get(POOL))))
        return Networks(core=_ranges.CORE, learned=learned[:LEARNED_MAX], out=_ranges.OUT)

    def pool(self) -> Pool:
        data = self._store.get(POOL)
        fetched = str(data.get("fetched_at") or "")
        lost = data.get("core_lost")
        error = str(data.get("error") or "")
        return Pool(fetched_at=Moment(fetched) if fetched else None, learned=len(learned_of(data)),
                    error=_ERRORS.get(error, ""),
                    stale=self._stale(data),
                    core_lost=tuple(Net4(str(p)) for p in lost)[:CORE_MAX] if isinstance(lost, list) else ())

    def _stale(self, data: dict[str, object]) -> bool:
        since = str(data.get("fetched_at") or data.get("first_fail_at") or "")
        if not since:
            return False
        try:
            age = self._clock.now() - self._clock.parse(since)
        except ValueError:
            return False
        return age >= timedelta(days=max(1, int(self._conf.get(POOL_STALE_DAYS))))

    # ── когда обновлять ──────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Обновить анонсы ближайшим тактом."""
        self._refresh = True

    def soon(self, seconds: float, *, unknown: bool = False) -> None:
        """Внеплановое обновление: при кандидате вне кэша — не чаще раза в 30 минут."""
        now = self._clock.now()
        if unknown:
            if self._unknown_at is not None and now - self._unknown_at < UNKNOWN_GAP:
                return
            self._unknown_at = now
        self._next = now + timedelta(seconds=self._jitter(seconds))

    def _due(self, data: dict[str, object]) -> bool:
        if self._refresh:
            self._refresh = False
            return True
        now = self._clock.now()
        if self._next is None:
            self._next = now + timedelta(seconds=self._jitter(CACHED_S if data.get("announced") else FIRST_S))
        return now >= self._next

    # ── такт ─────────────────────────────────────────────────────────────────

    def tick(self) -> Moment | None:
        data = self._store.get(POOL)
        if not self._pair.get().paired():
            if "first_fail_at" in data:
                data.pop("first_fail_at", None)
                self._store.put(POOL, data)
            return None
        if not self._due(data):
            return None
        hours = max(1, int(self._conf.get(POOL_HOURS)))
        self._next = self._clock.now() + timedelta(seconds=self._jitter(hours * 3600))
        self._update(data)
        return None

    def _update(self, data: dict[str, object]) -> None:
        announced = announced_of(data)                    # неответившая AS остаётся с прежним
        errors: list[PoolError] = []
        fetched = False
        url = str(self._conf.get(POOL_URL) or "")
        for asn in _asns(self._conf.get(POOL_ASNS)):
            prefixes, error = self._net.announced(asn, url)
            if error:
                errors.append(error)
                continue
            announced[str(asn)] = prefixes
            fetched = True
        raw_told = data.get("told")
        told: dict[str, object] = dict(raw_told) if isinstance(raw_told, dict) else {}
        said: list[Callable[[], object]] = []             # события — после записи отметок
        now = str(self._clock.moment())
        if fetched:
            every = sorted({p for ps in announced.values() for p in ps})
            data["error"] = "empty" if not every else ("fetch" if "fetch" in errors else errors[0] if errors else "")
            data["announced"], data["fetched_at"] = announced, now
            lost = core_lost(_ranges.CORE, every)
            kept = [x for x in learned_of(data) if str(x["prefix"]) in every]
            if len(kept) < len(learned_of(data)):
                log.info("пул Telegram: %d выученных префиксов больше не анонсируются — сняты",
                         len(learned_of(data)) - len(kept))
            data["learned"], data["core_lost"] = kept, lost
            if lost and told.get("core") != ",".join(lost):
                told["core"] = ",".join(lost)
                said.append(functools.partial(self._events.emit, evt_channel_pool_core_lost, "", {"prefix": lost[0]}))
            elif not lost and told.get("core"):
                told["core"] = ""
            if told.get("stale"):
                told["stale"] = ""
                said.append(lambda: self._events.emit(evt_channel_pool_ok, "", {}))
            data.pop("first_fail_at", None)
        else:
            data["error"] = "fetch" if "fetch" in errors or not errors else errors[0]
            data.setdefault("first_fail_at", now)
            if self._stale(data) and not told.get("stale"):
                told["stale"] = now
                since = str(data.get("fetched_at") or "")
                said.append(functools.partial(self._events.emit, evt_channel_pool_stale, "",
                                              {"since": since} if since else {}))
            log.warning("пул Telegram: анонсы не обновлены (%s) — пул прежний", data["error"])
        data["told"] = told
        self._store.put(POOL, data)
        for say in said:
            say()


_ERRORS: Final[dict[str, PoolError]] = {"fetch": "fetch", "parse": "parse", "empty": "empty"}


def _asns(raw: object) -> list[int]:
    out: list[int] = []
    for a in raw if isinstance(raw, (list, tuple)) else []:
        if isinstance(a, int) and not isinstance(a, bool):
            out.append(a)
        elif isinstance(a, str) and a.strip().isdigit():
            out.append(int(a.strip()))
    return out


__all__ = ["Pools", "announced_of", "core_lost", "learned_of", "narrowest"]
