"""_ping.py — пинг с сервера до шлюза и его внешний адрес: кэш на сутки, лениво;
отказ пинга помнится в памяти процесса."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Optional

from awgbot.agent.slots.link._ports import HostError, log

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link

PING_KEY = "routing_gw_ping"
PING_TTL = 24 * 3600
PING_FAIL_TTL = 300                   # с — отказ пинга помним: карточка не ждёт ping -c 3 на каждом открытии


def ping_forget(m: Link, slot_id: int) -> None:
    m.store.put(f"{PING_KEY}_{int(slot_id)}", "")
    m.ping_failed.pop(int(slot_id), None)


def cached(m: Link, key: str, slot_id: int) -> Optional[tuple[str, str]]:
    raw = m.store.get(f"{key}_{int(slot_id)}") or ""
    if not raw or " " not in raw:
        return None
    val, at = raw.split(" ", 1)
    try:
        age = m.age(at)
    except ValueError:
        return None
    return None if age > PING_TTL else (val, at)


def external_ip(m: Link, slot_id: int) -> Optional[str]:
    """Внешний адрес шлюза — эндпоинт пира линка, как его видит ВПС с
    последнего хендшейка. Один локальный exec, наружу ничего не уходит."""
    gw = m.p.h.gw_slot(slot_id)
    try:
        return m.p.host.peer_endpoint(gw.link_if)
    except HostError as e:
        log.warning("gateway: эндпоинт линка слота %s не прочитан: %s", gw.id, e)
        return None


def ping_cached(m: Link, slot_id: int) -> Optional[tuple[int, str]]:
    """(мс, когда) из кэша, если ему меньше суток."""
    c = cached(m, PING_KEY, slot_id)
    return (int(c[0]), c[1]) if c else None


def ping(m: Link, slot_id: int) -> Optional[int]:
    """Пинг с ВПС ДО шлюза: ICMP по линку на адрес шлюза, медиана трёх.
    Успех — в кэш; отказ — кэш снят, None, и отказ помнится
    (PING_FAIL_TTL): при лежащем шлюзе каждое открытие карточки иначе
    стоило ip addr и ping -c 3 -W 2 — секунды спиннера."""
    gw = m.p.h.gw_slot(slot_id)
    ms = m.p.host.ping_peer(gw.link_if)
    if ms is None:
        m.store.put(f"{PING_KEY}_{gw.id}", "")
        m.ping_failed[int(gw.id)] = time.monotonic()
        return None
    m.ping_failed.pop(int(gw.id), None)
    m.store.put(f"{PING_KEY}_{gw.id}", f"{int(ms)} {m.clock.moment()}")
    return int(ms)


def ping_failed_recently(m: Link, slot_id: int) -> bool:
    at = m.ping_failed.get(int(slot_id))
    return at is not None and time.monotonic() - at < PING_FAIL_TTL
