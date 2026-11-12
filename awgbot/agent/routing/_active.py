"""_active.py — активный слот: состав слотов для автомата, слот, который несёт
трафик, переключение рукой и автоматом, сводка для шапки администратора.

Ключи активного слота, ручного удержания и отметки автоматического переключения
— маршрутизации (одно определение здесь, на прежних местах — те же объекты).
Слоты (снятие активного слота, политика слотов, смена ключей, экраны) зовут эти
тела своим портом в прежней форме вызова.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, Optional

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.routing.live import log

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing

# Закрытое имя рядом — то, под которым ключ читают модуль, резерв, экраны и прежний
# слой (`self._RT_ACTIVE_KEY`): по нему ключ узнаёт разбор ключей состояния.
RT_ACTIVE_KEY = _RT_ACTIVE_KEY = "routing_active_gateway"
RT_SWITCHED_KEY = _RT_SWITCHED_KEY = "routing_switched_at"
RT_HOLD_KEY = _RT_HOLD_KEY = "routing_manual_hold"   # слот, на который переключили руками при отказе

SWITCH_WAIT_S: Final = 2.0                # сколько кнопка ждёт замок переключения, занятый автоматом


def rt_slots(r: "Routing") -> list[Any]:
    """Слоты для маршрутизации: из БД и последним виртуальный — у гостя на резерве
    запасной «шлюзы резерва» (reserve/rfzone), у хоста «шлюзы второго сервера»
    (reserve/rfpeer): последний кандидат, не липкий."""
    slots = list(r.p.slots.gateways())
    spare = r.p.reserve.guest_spare()
    if spare is None:
        spare = r.p.reserve.peer_slot()                  # у хоста — «шлюзы второго сервера» (reserve/rfpeer)
    if spare is not None and slots:
        slots.append(spare)
    return slots


def active_gateway(r: "Routing", slots: list[Any] | None = None) -> Any:
    """Слот, который несёт трафик: из состояния; ключа нет или слот убран —
    первый по порядку (предпочтительный, затем номер). slots — уже
    прочитанный состав (такт живости: активный — из того же списка)."""
    slots = r.rt_slots() if slots is None else slots
    if not slots:
        return None
    raw = r.store.get_state(RT_ACTIVE_KEY)
    if raw:
        for g in slots:
            if str(g.id) == raw:
                return g
    return slots[0]


def gateway_switch(r: "Routing", slot_id: int, *, manual: bool, wait: bool = False) -> Any:
    """Переложить трафик на слот: один маршрут в таблице фичи, маркировка
    не снимается. Стрики нового активного — его слотовые. manual — рукой:
    интервал автомата не трогается (он защищает от автомата, не от
    человека). Под замком переключения (routing.switch_lock), общим с
    тактом живости: кто активный, маршрут и запись в state — одной парой.
    wait — ждать замок сколько надо (снятие активного слота: отменять его
    из-за такта нельзя); иначе — SWITCH_WAIT_S, дальше отказ человеку."""
    if not r.p.routing.switch_lock.acquire(timeout=-1 if wait else r.switch_wait()):
        raise ServiceError("Выполняется автоматическое переключение шлюза — повтори через несколько секунд")
    try:
        return switch_now(r, slot_id, manual=manual)
    finally:
        r.p.routing.switch_lock.release()


def switch_now(r: "Routing", slot_id: int, *, manual: bool) -> Any:
    gw = r.p.slots.slot(slot_id)
    active = r.active_gateway()
    if active is not None and active.id == gw.id:
        return gw
    r.p.routing.switch_active(gw.link_if)
    # «лежащий» — недоступен по окну и не набрал трёх хороших подряд (ожил —
    # уже живой, хоть окно и помнит провал); считаем до сброса окна
    up = int(r.store.get_state(f"routing_gw_{gw.id}_up_streak") or 0)
    dead = r._rt_unavailable(gw.id) and up < r._RT_UP_STREAK
    # окно замеров нового активного — с чистого листа: неудачи со времён
    # резерва не должны тут же тянуть трафик обратно
    r._rt_window_reset(gw.id)
    # и память зондов обоих — как при автоматическом переключении: роли
    # поменялись, а база счётчиков и кэш вердикта сняты для прежней. Рост
    # rx, накопленный слотом в резерве, иначе сошёл бы за улику прохождения
    # в первый же такт новой роли.
    r._standby_forget(gw.id)
    if active is not None:
        r._standby_forget(active.id)
    with r.store.tx():
        r.store.set_state(RT_ACTIVE_KEY, str(gw.id))
        if manual:
            # Переключили руками на лежащий шлюз — значит, так надо: автомат
            # его не перекладывает обратно, пока он не оживёт. На живой —
            # удержания нет: упадёт, автомат переключит на живой резерв.
            r.store.set_state(RT_HOLD_KEY, str(gw.id) if dead else "")
        else:
            r.store.set_state(RT_SWITCHED_KEY, r.clock.moment())
    log.info("routing: %s переключение на слот %s (%s)",
             "ручное" if manual else "автоматическое", gw.id, gw.link_if)
    return gw


def routing_admin_status(r: "Routing") -> Optional[dict[str, Any]]:
    """Сводка для строки РФ-доступа в шапке админа: работает ли, кто несёт
    трафик, что с резервом. Без единого exec: шапка рисуется из кэша, а
    возраст хендшейка ей не нужен — живость слотов уже посчитал тик.
    None — слотов нет."""
    slots = r.p.slots.gateways()
    if not slots:
        return None
    active = r.active_gateway()

    def _name(g: Any) -> str:
        if r.p.slots.virtual(g):
            return g.label or f"шлюз {g.id}"             # «шлюзы «Beta»» — устройства нет
        dev = r.p.devices.device(g.device_id)
        name = dev.name if dev is not None else f"шлюз {g.id}"
        return f"{name} ({g.label})" if g.label else name

    standby = []
    for g in slots:
        if active is not None and g.id == active.id:
            continue
        unavailable = r._rt_unavailable(g.id)
        up = int(r.store.get_state(f"routing_gw_{g.id}_up_streak") or 0)
        alive = up >= r._RT_UP_STREAK and not unavailable
        standby.append({"name": _name(g), "slot": g.id,
                        "state": "alive" if alive else ("dead" if unavailable else "unknown")})
    return {"ok": r.link_ok(),
            "active": _name(active) if active is not None else "",
            "active_slot": active.id if active is not None else 0,
            "active_virtual": bool(active is not None and r.p.slots.virtual(active)),
            "standby": standby}
