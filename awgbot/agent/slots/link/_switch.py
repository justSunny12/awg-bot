"""_switch.py — переключение трафика на слот: маршрут в таблице фичи, активный слот,
ручное удержание и отметка автоматического переключения."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.link._ports import log
from awgbot.agent.slots.link._rows import RT_ACTIVE_KEY

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link

RT_SWITCHED_KEY = "routing_switched_at"


def gateway_switch(m: Link, slot_id: int, *, manual: bool, wait: bool = False) -> Any:
    """Переложить трафик на слот: один маршрут в таблице фичи, маркировка
    не снимается. Стрики нового активного — его слотовые. manual — рукой:
    интервал автомата не трогается (он защищает от автомата, не от
    человека). Под замком переключения (routing.switch_lock), общим с
    тактом живости: кто активный, маршрут и запись в state — одной парой.
    wait — ждать замок сколько надо (снятие активного слота: отменять его
    из-за такта нельзя); иначе — SWITCH_WAIT_S, дальше отказ человеку."""
    if not m.p.host.switch_lock().acquire(timeout=-1 if wait else m.p.h.switch_wait()):
        raise ServiceError("Выполняется автоматическое переключение шлюза — повтори через несколько секунд")
    try:
        return switch_now(m, slot_id, manual=manual)
    finally:
        m.p.host.switch_lock().release()


def switch_now(m: Link, slot_id: int, *, manual: bool) -> Any:
    gw = m.gw_slot(slot_id)
    active = m.active_gateway()
    if active is not None and active.id == gw.id:
        return gw
    m.p.host.switch_active(gw.link_if)
    # «лежащий» — недоступен по окну и не набрал трёх хороших подряд (ожил —
    # уже живой, хоть окно и помнит провал); считаем до сброса окна
    up = int(m.store.get(f"routing_gw_{gw.id}_up_streak") or 0)
    dead = m.p.nb.rt_unavailable(gw.id) and up < m.p.nb.rt_up_streak()
    # окно замеров нового активного — с чистого листа: неудачи со времён
    # резерва не должны тут же тянуть трафик обратно
    m.p.nb.rt_window_reset(gw.id)
    # и память зондов обоих — как при автоматическом переключении: роли
    # поменялись, а база счётчиков и кэш вердикта сняты для прежней. Рост
    # rx, накопленный слотом в резерве, иначе сошёл бы за улику прохождения
    # в первый же такт новой роли.
    m.p.nb.standby_forget(gw.id)
    if active is not None:
        m.p.nb.standby_forget(active.id)
    with m.store.tx():
        m.store.put(RT_ACTIVE_KEY, str(gw.id))
        if manual:
            # Переключили руками на лежащий шлюз — значит, так надо: автомат
            # его не перекладывает обратно, пока он не оживёт. На живой —
            # удержания нет: упадёт, автомат переключит на живой резерв.
            m.store.put(m.p.nb.rt_hold_key(), str(gw.id) if dead else "")
        else:
            m.store.put(RT_SWITCHED_KEY, m.clock.moment())
    log.info("routing: %s переключение на слот %s (%s)",
             "ручное" if manual else "автоматическое", gw.id, gw.link_if)
    return gw
