"""Мир главной администратора для стенда экранов: замер хоста, типичная установка (профили, устройства, трафик и
«на связи», истекающая подписка, устройство без профиля) — только операциями договоров.

Время мира идёт вперёд: заведение — за `LEAD` до `NOW`, замер ресурсов — в `NOW` (строка свежести главной — момент
этого замера).
"""
from __future__ import annotations

from datetime import timedelta

from awgbot.agent.routing import api as routing_api
from awgbot.proto.types import WgKey, WgPriv

from . import world as W
from . import world_people as P
from .host import IFACE, SUBNET, _key
from .world import World

G = P.G
MIB = 1024 ** 2
HOST = "pi"                                   # имя хоста эталонов 4.2.0 (`socket.gethostname` подменой)
ADM = 2                                       # профиль администратора: №1 — служебный


async def base(w: World) -> None:
    """Только администратор (4.2.0: `_base`): его профиль, база замера процессора."""
    W.at(w, P.NOW - P.LEAD)
    await W.admin(w)
    m = w.agent.model
    m.ram_total, m.ram_available = 7812 * MIB, (7812 - 3200) * MIB
    m.disks = {"/": (200 * G, int(10.4 * G))}
    m.cpu_step = (12, 100)


async def routing(w: World, *, enabled: bool = True) -> None:
    """Доступ через шлюзы развёрнут (4.2.0: `_routing`) — развёртыванием обвязки от администратора над моделью
    хоста; выключенный — его же выключателем. Слотов нет: живость доступа не замерялась."""
    await w.wire(w.admin, routing_api.Api, "routing", "provision")
    if not enabled:
        await w.wire(w.admin, routing_api.Api, "routing", "enabled_put", False)


async def finish(w: World, *, uptime: int = 3 * 86400) -> None:
    """Часы на `NOW`, замер ресурсов (12 % процессора между двумя чтениями замера) и живость AWG."""
    w.agent.model.uptime = uptime
    W.at(w, P.NOW)
    await W.measure(w)
    await P.alive(w)


async def people(w: World) -> None:
    """Типичная установка (4.2.0: `_people`): у администратора два устройства; Ксюша — год, два устройства; Боря —
    месяц, предел одно устройство, истекает через два дня; Петя приглашение не принял; пир без профиля; трафик
    месяца и «на связи» — телефон Ксюши и iPhone администратора."""
    await base(w)
    iphone, _mac = [await P.device(w, w.admin, ADM, n) for n in ("iPhone", "MacBook")]
    ks = await P.owner(w, "Ксюша", 2001)
    phone, laptop = [await P.device(w, 2001, ks, n) for n in ("Телефон", "Ноутбук")]
    br = await P.owner(w, "Боря", 2002, limit=1, kind="month")
    tablet = await P.device(w, 2002, br, "Планшет")
    await W.profile(w, "Петя", 2)
    await P.dates(w, br, P.NOW - timedelta(days=28), P.NOW + timedelta(days=2))
    w.inner("devices").quarantine(WgKey(_key(70)), WgPriv(_key(71)), f"{SUBNET}.70", IFACE)
    P.poll(w)
    model = w.agent.model
    for dev, rx, tx in ((phone, 3 * G, int(0.6 * G)), (laptop, G // 2, G // 10), (iphone, 2 * G, G // 5),
                        (tablet, G // 4, G // 20)):
        peer = model.peer_of(dev.address)
        peer.rx, peer.tx = peer.rx + rx, peer.tx + tx
    for dev in (phone, iphone):
        model.peer_of(dev.address).handshake = int(P.NOW.timestamp())
    W.at(w, P.NOW)
    P.poll(w)


__all__ = ["ADM", "HOST", "base", "finish", "people", "routing"]
