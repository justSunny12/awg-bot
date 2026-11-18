"""_learn.py — выучить адреса Telegram по стуку в порт приёма.

Только пока гостевая зона этого сервера обслуживает пользователей второй стороны (`Pair.serving`):
адрес, с которого в порт приёма пришло не меньше `tg_pool_learn_syn` SYN (динамический набор
файервола хоста: SYN виден до отбрасывания), вне пула и внутри анонса AS Telegram, выучивается
префиксом самого узкого анонса — строкой журнала, без уведомления. Шире /12 не учим; потолок
выученных — `tg_pool_max`. Адрес вне анонсов — повод обновить анонсы раньше (анонс мог появиться
после кэша). Набор не прочитан — такт пропущен («не узнать» — не «никто не стучался»). Выученное
ложится в состояние модуля: его коммит будит такт резерва, который отдаёт сети гостевой зоне.
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Final

from awgbot.agent.channels.telegram import _ranges
from awgbot.agent.channels.telegram._host import Host, Refused
from awgbot.agent.channels.telegram._pool import Pools, announced_of, learned_of, narrowest
from awgbot.agent.channels.telegram.api import Pair
from awgbot.agent.channels.telegram.model import POOL_LEARN_SYN, POOL_MAX
from awgbot.agent.channels.telegram.store import POOL, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.wiring import Bind
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.telegram")

UNKNOWN_SOON_S: Final = 60


class Learn:
    def __init__(self, *, store: Store, conf: Conf, clock: Clock, host: Host, pair: Bind[Pair], pools: Pools) -> None:
        self._store: Final = store
        self._conf: Final = conf
        self._clock: Final = clock
        self._host: Final = host
        self._pair: Final = pair
        self._pools: Final = pools

    def tick(self) -> Moment | None:
        if not self._pair.get().serving():
            return None
        try:
            seen = self._host.seen()
        except Refused as e:
            log.info("пул Telegram: кто стучался в порт приёма — не прочитано (%s)", e)
            return None
        if not seen:
            return None
        syn = max(1, int(self._conf.get(POOL_LEARN_SYN)))
        ceiling = max(1, int(self._conf.get(POOL_MAX)))
        data = self._store.get(POOL)
        announced = announced_of(data)
        learned = learned_of(data)
        pool = set(_ranges.CORE) | {str(x["prefix"]) for x in learned}
        added = 0
        for addr, hits in seen:
            if hits < syn or narrowest(addr, pool):
                continue                                  # мало стука или уже в пуле
            best, best_asn = "", ""
            for asn, prefixes in announced.items():
                p = narrowest(addr, prefixes)
                if p and (not best or ipaddress.ip_network(p).prefixlen > ipaddress.ip_network(best).prefixlen):
                    best, best_asn = p, asn
            if not best:
                log.info("пул Telegram: %d SYN с %s — адрес вне анонсов AS Telegram, не учу", hits, addr)
                self._pools.soon(UNKNOWN_SOON_S, unknown=True)
                continue
            if ipaddress.ip_network(best).prefixlen < _ranges.LEARNED_MIN_PREFIX:
                log.info("пул Telegram: анонс %s шире /%d — не учу", best, _ranges.LEARNED_MIN_PREFIX)
                continue
            if len(learned) >= ceiling:
                log.warning("пул Telegram: потолок выученных (%d) — %s не добавлен", ceiling, best)
                break
            learned.append({"prefix": best, "asn": best_asn, "at": str(self._clock.moment()), "addr": addr})
            pool.add(best)
            added += 1
            log.warning("пул Telegram: выучена сеть %s (AS%s) по %d SYN с %s на порт приёма", best, best_asn, hits,
                        addr)
        if added:
            data["learned"] = learned
            self._store.put(POOL, data)
        return None


__all__ = ["Learn"]
