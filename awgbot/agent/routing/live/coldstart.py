"""coldstart.py — шаг старта `routing.cold_start`: выбор несущего слота после перезагрузки хоста.

Тёплый старт (перезапустился только агент) — сохранённый несущий: людям адрес не меняем. Холодный (номер
загрузки хоста сменился с прошлого старта или несущий не записан): предпочтительного нет, а несущий записан —
он и остаётся, без зондов; иначе первый отвечающий в порядке `ranked` (предпочтительный, сохранённый, прочие
по номеру), никто не отвечает — первый в этом порядке; функция выключена — первый в порядке без зондов. Выбор
пишется в ключ всегда: несущий — записанный факт, его читают `routing.active()` и такт. Политика слотов — до
зондов: после перезагрузки правил слотов ещё нет, и зонд резервного слота шёл бы основной таблицей, отвечая
«в порядке» и за мёртвый линк. Номер загрузки помнится при каждом старте (`routing_host_boot_id`).
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import engine
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import probes
from awgbot.agent.routing.live.tick import policy
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.store import ACTIVE, BOOT
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.routing")


def cold(c: Core) -> bool:
    try:
        cur = str(c.health.boot().id)
    except (HostRefused, ApiError) as e:
        log.warning("routing: загрузка хоста не прочитана: %s", e)
        cur = ""
    stored = c.store.get(BOOT)
    is_cold = not c.store.get(ACTIVE)
    if cur:
        is_cold = is_cold or not stored or stored != cur
        c.store.put(BOOT, cur)
    return is_cold


def _set(c: Core, g: Cand) -> None:
    c.store.put(ACTIVE, str(g.slot))
    try:
        act_mod.missed("холодный старт", c.host.active_put(c.table(), g.link))
    except HostRefused as e:
        log.warning("routing: холодный старт, слот %s: %s", g.slot, e)
    log.info("routing: холодный старт — трафик через слот %s (%s)", g.slot, g.link)


def start(c: Core) -> None:
    found = act_mod.cands(c)
    if not found:
        return
    saved = act_mod.active(c, found)
    if not cold(c):
        return
    order = act_mod.ranked(found, saved)
    # маршрут таблицы доступа — до зондов, как и прочая политика: в сохранённый, а его нет — в первый по порядку
    policy(c, found, saved or order[0])
    if act_mod.preferred(found) is None and c.store.get(ACTIVE):
        # записанный несущий (и чужой линии: его уведёт такт, сказав об этом) — без зондов, как обещает снятие ⭐
        return
    if not (engine.available(c) and c.on()):
        _set(c, order[0])
        return
    for g in order:
        if probes.slot_probe(c, g, active=False) == "ok":
            _set(c, g)
            return
    _set(c, order[0])


__all__ = ["cold", "start"]
