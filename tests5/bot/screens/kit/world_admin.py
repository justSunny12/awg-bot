"""Мир главной администратора для стенда экранов: замер хоста, типичная установка (профили, устройства, трафик и
«на связи», истекающая подписка, устройство без профиля), один шлюз, несущий трафик, с учётом через шлюзы — только
операциями договоров.

Время мира идёт вперёд: заведение — за `LEAD` до `NOW`, замер ресурсов — в `NOW` (строка свежести главной — момент
этого замера).
"""
from __future__ import annotations

import asyncio

from collections.abc import Sequence
from datetime import timedelta

from awgbot.agent.devices import api as devices_api
from awgbot.agent.migration import api as migration_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.access.model import DeviceId
from awgbot.agent.devices.model import Device
from awgbot.core.iface.model import Peer
from awgbot.proto.types import Addr4, IfName, Net4, WgKey

from . import world as W
from . import world_pair as WP
from . import world_people as P
from .host import IFACE, SUBNET, _key
from .pair import Pair
from .world import World

G = P.G
MIB = 1024 ** 2
HOST = "pi"                                   # имя хоста эталонов 4.2.0 (`socket.gethostname` подменой)
GATEWAY = "NASPi"                             # шлюз эталонов главной: устройство администратора
RF_UP, RF_DN = G // 10, G // 2                # через шлюзы за месяц у телефона Ксюши: 0,6 ГБ
ADM = 2                                       # профиль администратора: №1 — служебный
KS = 3                                        # профиль Ксюши у типичной установки


def quarantined(w: World, pub: int, address: str) -> DeviceId | None:
    """Чужой пир в ядре сервера, как его оставляет сверка пиров: карантинное устройство с общим ключом сервера
    (`iface.psk`) и тот же пир в модели интерфейса тем же шагом. Своего общего ключа у чужого пира сверка не
    знает; состояния, которого она не даёт, мир не держит."""
    key, psk, ip = WgKey(_key(pub)), w.agent.model.psk(), Addr4(address)
    got: DeviceId | None = w.inner("devices").quarantine(key, psk, ip, IfName(IFACE))
    w.agent.model.peer_put(IFACE, Peer(pub=key, psk=psk, ips=(Net4(f"{ip}/32"),)))
    return got


async def base(w: World) -> None:
    """Только администратор (4.2.0: `_base`): его профиль, база замера процессора."""
    W.at(w, P.NOW - P.LEAD)
    await W.admin(w)
    m = w.agent.model
    m.ram_total, m.ram_available = 7812 * MIB, (7812 - 3200) * MIB
    m.disks = {"/": (200 * G, int(10.4 * G))}
    m.cpu_step = (12, 100)


async def routing(w: World, *, enabled: bool = True) -> None:
    """Доступ через шлюзы развёрнут (4.2.0: `_routing`) — развёртыванием от администратора над моделью хоста, как
    кнопкой «🚀 Развернуть». Включить без шлюзов нельзя — включит тот же администратор, когда подключит первый шлюз
    (`world_pair.join`); выключенный (`enabled=False`) остаётся выключенным."""
    await w.wire(w.admin, routing_api.Api, "routing", "provision")
    # «Развернуть» принимает развёртывание, исход доводит такт модуля — в своём потоке, как у планировщика
    await asyncio.to_thread(w.agent.tick, "routing.provision")
    w.access_due = enabled


async def finish(w: World, *, uptime: int = 3 * 86400) -> None:
    """Часы на `NOW`, замер ресурсов (12 % процессора между двумя чтениями замера) и живость AWG."""
    w.agent.model.uptime = uptime
    W.at(w, P.NOW)
    await W.measure(w)
    await P.alive(w)


async def people(w: World, *, online: bool = True) -> None:
    """Типичная установка на сервере без шлюзов (4.2.0: `_people`): только администратор и `crowd`."""
    await base(w)
    await crowd(w, online=online)


async def crowd(w: World, *, online: bool = True, rf: bool = False,
                admin_devices: Sequence[str] = ("iPhone", "MacBook")) -> None:
    """Люди типичной установки (4.2.0: `_people`) поверх администратора: у него два устройства (`admin_devices` —
    имена по порядку заведения, первое — тот, кто «на связи» и с трафиком); Ксюша — год, два
    устройства; Боря — месяц, предел одно устройство, истекает через два дня; Петя приглашение не принял; пир без
    профиля; трафик месяца — двумя опросами, «на связи» (`online`) — телефон Ксюши и iPhone администратора; `rf` —
    телефон Ксюши ходил через шлюзы (`RF_UP` + `RF_DN`; таблица учёта на хосте уже стоит). Часы — до `NOW`."""
    iphone = [await P.device(w, w.admin, ADM, n) for n in admin_devices][0]
    ks = await P.owner(w, "Ксюша", 2001)
    phone, laptop = [await P.device(w, 2001, ks, n) for n in ("Телефон", "Ноутбук")]
    br = await P.owner(w, "Боря", 2002, limit=1, kind="month")
    tablet = await P.device(w, 2002, br, "Планшет")
    await W.profile(w, "Петя", 2, "year")
    await P.dates(w, br, P.NOW - timedelta(days=28), P.NOW + timedelta(days=2))
    quarantined(w, 70, f"{SUBNET}.70")
    P.poll(w)
    model = w.agent.model
    for dev, rx, tx in ((phone, 3 * G, int(0.6 * G)), (laptop, G // 2, G // 10), (iphone, 2 * G, G // 5),
                        (tablet, G // 4, G // 20)):
        peer = model.peer_of(dev.address)
        peer.rx, peer.tx = peer.rx + rx, peer.tx + tx
    if rf:
        model.acct.grow(RF_UP, RF_DN, phone.id)
    if online:
        for dev in (phone, iphone):
            model.peer_of(dev.address).handshake = int(P.NOW.timestamp())
    W.at(w, P.NOW)
    P.poll(w)


async def carried(p: Pair, *, people: bool = True, online: bool = True, rf: int = 0, resolver: bool = True) -> None:
    """Сервер с одним шлюзом «NASPi» (устройство администратора), который несёт трафик: доступ развёрнут, шлюз
    подключён сопряжением, серия удачных тактов живости (аплинк молчит со дня подключения — устройство шлюза не «на
    связи»); первый опрос со слотом ставит таблицу учёта. `people` — люди `crowd` с трафиком через шлюзы у телефона
    Ксюши; без людей — `rf` байт через шлюзы от устройства, которого в составе уже нет (счётчики пиров его не
    видят); `resolver` — резолвер обвязки стоит на хосте (нет — самопроверка доступа не проходит с первого такта,
    учёт через шлюзы идёт и без неё). Часы — на `NOW`. Нужно `p.sessions()`."""
    w = p.server.world
    w.agent.model.dnsmasq = resolver
    await base(w)
    await routing(w)
    nas = await P.device(w, w.admin, ADM, GATEWAY)
    await WP.join(p, device=nas.id)
    await WP.alive(p, uplink=False)
    P.poll(w)
    if people:
        await crowd(w, online=online, rf=True)
        return
    P.poll(w)
    if rf:
        w.agent.model.acct.grow(rf, 0)
    W.at(w, P.NOW)
    P.poll(w)


async def own(w: World, profile: int) -> dict[str, Device]:
    """Видимые записи устройств профиля по имени — глазами администратора."""
    got = await w.wire(w.admin, devices_api.Api, "devices", "list", profile)
    return {str(d.name): d for d in got.items}


async def migration(w: World, *, live: tuple[str, ...] = ()) -> None:
    """Идёт переезд профилей: администратор поднял второй интерфейс (`migration.prepare` — порт и подсеть выбирает
    подготовка) и включил переезд (`migration.start`) — состав заморожен по рукопожатиям за срок живости, двойники
    родились устройствам; телефон Ксюши уже подключился к своему двойнику (рукопожатие пира двойника в модели хоста,
    опрос трафика его видит). `live` — её устройства, рукопожавшиеся сутки назад: недавно активные (войдут в состав),
    но не на связи. Часы стоят."""
    now = int(w.clock.now().timestamp())
    for dev in (await own(w, KS)).values():
        if dev.name in live:
            w.agent.model.peer_of(dev.address).handshake = now - 86400
    if live:
        P.poll(w)
    await w.wire(w.admin, migration_api.Api, "migration", "prepare", None, None)
    await w.wire(w.admin, migration_api.Api, "migration", "start")
    twin = (await own(w, KS))["Телефон"]
    assert twin.twin_of is not None, "в видимых записях — не двойник"
    w.agent.model.peer_of(twin.address).handshake = now
    P.poll(w)


__all__ = ["ADM", "GATEWAY", "HOST", "KS", "RF_DN", "RF_UP", "base", "carried", "crowd", "finish", "migration", "own",
           "people", "routing"]
