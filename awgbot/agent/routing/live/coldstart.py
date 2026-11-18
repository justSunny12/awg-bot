"""coldstart.py — шаг старта `routing.cold_start`: выбор несущего слота после перезагрузки хоста.

Тёплый старт (перезапустился только агент) — сохранённый несущий: людям адрес не меняем. Холодный (номер
загрузки хоста сменился с прошлого старта или несущий не записан) — предпочтительный, если отвечает; иначе
сохранённый, если отвечает; иначе любой отвечающий; иначе предпочтительный всё равно. Запасной слот на
холодном старте не выбирается. Политика слотов — до зондов: после перезагрузки правил слотов ещё нет, и зонд
запасного шёл бы основной таблицей, отвечая «в порядке» и за мёртвый линк. Номер загрузки помнится при
каждом старте (`routing_host_boot_id`).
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


def _set(c: Core, g: Cand, found: list[Cand]) -> None:
    cur = act_mod.active(c, found)
    if cur is not None and cur.slot == g.slot:
        return
    c.store.put(ACTIVE, str(g.slot))
    try:
        act_mod.missed("холодный старт", c.host.active_put(c.table(), g.link))
    except HostRefused as e:
        log.warning("routing: холодный старт, слот %s: %s", g.slot, e)
    log.info("routing: холодный старт — трафик через слот %s (%s)", g.slot, g.link)


def start(c: Core) -> None:
    found = act_mod.cands(c)
    gws = [g for g in found if not g.spare]
    if not gws:
        return
    saved = act_mod.active(c, found)
    preferred = next((g for g in gws if g.preferred), None)
    if saved is None or saved.spare:
        saved = preferred or gws[0]
    if not cold(c):
        return
    policy(c, found, saved)
    if preferred is None:
        return
    if not (engine.available(c) and c.on()):
        _set(c, preferred, found)
        return
    order = [preferred] + [g for g in (saved,) if g.slot != preferred.slot] + \
        [g for g in gws if g.slot not in (preferred.slot, saved.slot)]
    for g in order:
        if probes.slot_probe(c, g, active=False) == "ok":
            _set(c, g, found)
            return
    _set(c, preferred, found)


__all__ = ["cold", "start"]
