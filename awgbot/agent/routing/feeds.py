"""feeds.py — такт `routing.feeds`: фиды локальной сети для шлюзов (фид доменов и подсети сервисов) —
скачать на сервере и отдать слотам (`slots.feeds_put`; доставка шлюзам — их дело).

Только пока хотя бы у одного пригодного слота включён VPN-транзит: без него фиды никому не нужны, и ходить
за ними — лишняя сеть. Срок похода — период обновления общих списков с разбросом ±40 % (`gwlink_lan_feeds_at`;
«прошло шесть часов» внутри такта — метроном); неудача (404, короткий фид) — повтор через полчаса, а не
каждым тактом. Фидов у слотов нет вовсе (восстановление копии на новом сервере) — поход сразу.

Негодное не заменяет прежнее: короткий фид доменов и пустые подсети не публикуются. Часть источников подсетей
не ответила, а прежний фид есть, — такой сбор не публикуется (подсети сервиса, чей список не пришёл, ушли бы
со шлюзов до следующего похода), повтор скоро; но не бессрочно: после трёх неполных сборов подряд неполный
публикуется (источник пропал надолго). Прежнего фида нет — неполный лучше пустого: публикуется без отметки
удачной сверки (`checked_at = None`), повтор скоро.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.store import FEEDS_AT, FEEDS_MISS
from awgbot.agent.slots.model import FEED_NETS_MAX
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4

log = logging.getLogger("awgbot.agent.routing")

ITDOG: Final = "https://raw.githubusercontent.com/itdoginfo/allow-domains/main"
DOMAINS_URL: Final = ITDOG + "/Russia/inside-dnsmasq-ipset.lst"
SERVICES: Final = ("telegram", "meta", "twitter", "cloudflare", "discord")
GOOG_URL: Final = "https://www.gstatic.com/ipranges/goog.json"
MISS_MAX: Final = 3                      # неполных сборов подряд при прежнем фиде — потом публикуется неполный
RETRY_S: Final = 1800
MIN_LINES: Final = 10                    # короче — не фид


def _nets(raw: list[str]) -> list[Net4]:
    out: set[str] = set()
    for n in raw:
        try:
            out.add(str(ipaddress.IPv4Network(n, strict=False)))
        except ValueError:
            continue
    return [Net4(n) for n in sorted(out, key=ipaddress.IPv4Network)][:FEED_NETS_MAX]


def tick(c: Core) -> None:
    if not any(s.usable and s.lan_mode for s in c.slots.list()):
        return
    now = c.epoch()
    every = c.lists_hours() * 3600
    held = c.slots.feeds()
    nxt = c.store.get(FEEDS_AT)
    if nxt.isdigit() and now < int(nxt) and held.hash:
        return
    c.store.put(FEEDS_AT, str(now + int(c.spread(every))))

    def soon() -> None:
        c.store.put(FEEDS_AT, str(now + int(c.spread(RETRY_S))))

    body, err, _code = c.net.fetch(DOMAINS_URL)
    if body is None or len(re.findall(r"(?m)^ipset=/", body)) < MIN_LINES:
        log.warning("routing: фид доменов локальной сети не получен (%s)", err or "короткий")
        soon()
        return
    raw: list[str] = []
    missed: list[str] = []
    for svc in SERVICES:
        text, err, _code = c.net.fetch(f"{ITDOG}/Subnets/IPv4/{svc}.lst")
        if text is None:
            log.info("routing: подсети %s не получены (%s)", svc, err)
            missed.append(svc)
            continue
        raw += re.findall(r"(?m)^\d+\.\d+\.\d+\.\d+/\d+$", text)
    goog, err, _code = c.net.fetch(GOOG_URL)
    if goog is not None:
        raw += re.findall(r'"ipv4Prefix"\s*:\s*"(\d+\.\d+\.\d+\.\d+/\d+)"', goog)
    else:
        missed.append("goog")
    nets = _nets(raw)
    if not nets:
        log.warning("routing: подсети локальной сети не получены ни из одного источника")
        soon()
        return
    if missed and held.hash:
        miss = int(c.store.get(FEEDS_MISS) or 0) + 1
        if miss < MISS_MAX:
            c.store.put(FEEDS_MISS, str(miss))
            log.warning("routing: подсети %s не получены — прежний фид остаётся (%d из %d)", ", ".join(missed), miss,
                        MISS_MAX)
            soon()
            return
        log.warning("routing: подсети %s не получены %d раз подряд — публикую фид без них", ", ".join(missed), miss)
        missed = []                                      # дальше — как полный сбор
    c.store.put(FEEDS_MISS, "")
    try:
        c.slots.feeds_put(body, nets, None if missed else c.clock.moment())
    except (ApiError, HostRefused) as e:
        log.warning("routing: фиды локальной сети не записаны: %s", e)
        soon()
        return
    if missed:
        soon()


__all__ = ["DOMAINS_URL", "GOOG_URL", "ITDOG", "MISS_MAX", "SERVICES", "tick"]
