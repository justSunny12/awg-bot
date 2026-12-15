"""coldstart.py — шаг старта `routing.cold_start`: выбор несущего слота после перезагрузки хоста.

Тёплый старт (перезапустился только агент) — сохранённый несущий: людям адрес не меняем. Холодный (номер
загрузки хоста сменился с прошлого старта или несущий не записан): записанный несущий остаётся, без зондов —
последний использованный шлюз, людям адрес не меняем; записи нет — первый отвечающий по номеру слота, никто не
отвечает — первый по номеру; функция выключена — первый по номеру без зондов. Записанный несущий в замене
устройства (его линк в карантине, пересылки нет — беречь нечего) уступает только отвечающему: остальные слоты
зондируются по номеру, первый ответивший становится несущим; никто не ответил или функция выключена — запись
остаётся. Это выбор старта: ни события, ни отметки переключения, интервал автомата не тратится; по концу замены
трафик сам не возвращается. Выбор пишется в ключ всегда: несущий — записанный факт, его читают `routing.active()` и такт; кроме ключа слота чужой
линии — его уводит такт, сказав об этом, а старт не трогает ни ключа, ни маршрута и не зондирует. Ключ слота,
строки которого нет, — то же, что пустой. Политика слотов — до зондов: после перезагрузки правил слотов ещё
нет, и зонд резервного слота шёл бы основной таблицей, отвечая «в порядке» и за мёртвый линк; маршрут, который
она поставила, выбор второй раз не ставит. Номер загрузки помнится при каждом старте (`routing_host_boot_id`).
Слот в замене устройства не зондируется (линк в карантине — замер был бы о карантине) и стоит в порядке последним.
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import engine
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import probes
from awgbot.agent.routing.live.tick import policy, route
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


def _set(c: Core, g: Cand, routed: Cand) -> None:
    """Выбор — в ключ; маршрут — только если политика поставила его в другой слот (`routed`)."""
    c.store.put(ACTIVE, str(g.slot))
    ok = route(c, f"холодный старт, слот {g.slot}", g) if g.slot != routed.slot else not c.mem.unrouted
    if ok:
        log.info("routing: холодный старт — трафик через слот %s (%s)", g.slot, g.link)


def start(c: Core) -> None:
    rows = c.slots.list()
    found = act_mod.cands(c, rows)
    if not found:
        return
    saved = act_mod.active(c, found)
    if not cold(c):
        return
    if act_mod.foreign(c.store.get(ACTIVE), rows) is not None:
        return
    order = act_mod.ranked(found, saved)
    # маршрут таблицы доступа — до зондов, как и прочая политика: в сохранённый, а его нет — в первый по порядку
    routed = saved or order[0]
    policy(c, found, routed)
    if saved is not None and not saved.replacing:
        # записанный несущий — последний использованный: остаётся без зондов, людям адрес не меняем
        return
    if not (engine.available(c) and c.on()):
        if saved is None:
            _set(c, order[0], routed)
        return
    for g in order:
        if not g.replacing and probes.slot_probe(c, g, active=False) == "ok":
            _set(c, g, routed)
            return
    if saved is None:                                     # записанный в замене при молчании прочих — остаётся
        _set(c, order[0], routed)


__all__ = ["cold", "start"]
