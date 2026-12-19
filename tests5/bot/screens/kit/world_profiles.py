"""Мир раздела «👥 Профили» для стенда экранов — только операциями договоров (функции `world`, `world_people`,
`world_admin`). Номера — те же, что у эталонов 4.2.0 (`shots_admin_common.py`): порядок заведения фиксирован, и
каждая функция сверяет выданные номера.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Awaitable, Callable

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.routing import api as routing_api
from awgbot.agent.settings import api as settings_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.proto.types import Bytes

from . import world as W
from . import world_admin as A
from . import world_pair as WPR
from . import world_people as P
from .pair import Pair
from .world import World

ADM = A.ADM                                   # профиль администратора: №1 — служебный
KS, BR, PT = 3, 4, 5                          # Ксюша, Боря, Петя (приглашение не принято)
KS_TG, BR_TG = 2001, 2002
ANN, ANN_TG = 6, 2010                         # Аня из «значков» списка
MANY = ("Аня", "Вера", "Гоша", "Даша", "Егор", "Женя", "Зоя", "Иван", "Катя")
STEP = timedelta(seconds=30)                  # шаг часов между опросами трафика
FOREVER = 6                                   # первый профиль после типичной установки
# профили матрицы строки трафика через шлюзы (4.2.0: `_RF_MATRIX`): имя, доступ выдан; у каждого — «Телефон»
RF_MATRIX = (("Аня", True), ("Боря", False), ("Вера", False), ("Гоша", True))
RF_GB = {"Вера": 4, "Гоша": 4}                # трафик матрицы через шлюзы за месяц, ГБ (4.2.0: `_RF_MATRIX`)
PHONE, IPHONE = 3, 1                          # телефон Ксюши и iPhone администратора у типичной установки
MORE = ("Планшет", "Часы", "ТВ", "Приставка", "Рабочий", "Ноут 2", "Колонка")   # ещё устройства Ксюши
LAPSE = P.NOW - timedelta(days=1)             # конец подписки Бори, который прошёл без такта сроков


async def people(w: World) -> None:
    """Типичная установка (4.2.0: `_people`): у администратора два устройства; Ксюша — год, два устройства, на
    связи; Боря — месяц, предел одно устройство, истекает через два дня; Петя приглашение не принял; пир без
    профиля. Часы — на `NOW`."""
    await A.people(w)


async def quiet(w: World) -> None:
    """Только что установленный бот: профиль администратора, больше никого (4.2.0: `_quiet`)."""
    await A.base(w)
    W.at(w, P.NOW)


async def ks_blocked(w: World) -> None:
    """Ксюша закрыта администратором без уведомления, без приостановки (4.2.0: `_ks_blocked`)."""
    await people(w)
    await P.block(w, KS, "admin_silent", None)


async def many_clients(w: World) -> None:
    """Двенадцать профилей — список листается (4.2.0: `_many_clients`)."""
    await people(w)
    for i, name in enumerate(MANY, 1):
        assert await P.owner(w, name, 2100 + i) == PT + i


async def br_expired(w: World) -> None:
    """Подписка Бори кончилась вчера (4.2.0: `_br_expired`)."""
    await people(w)
    await P.dates(w, BR, P.NOW - timedelta(days=31), P.NOW - timedelta(days=1))


async def online(w: World, uid: int, profile: int) -> None:
    """Все устройства профиля на связи (4.2.0: `_online` — рукопожатие в `NOW`): рукопожатие пиров модели хоста
    и опрос трафика шагом часов позже."""
    devs: list[Device] = list((await w.wire(uid, devices_api.Api, "devices", "list", profile)).items)
    for dev in devs:
        w.agent.model.peer_of(dev.address).handshake = int(P.NOW.timestamp())
    W.at(w, w.clock.now() + STEP)
    P.poll(w)


async def clients_icons(w: World) -> None:
    """Значки списка по приоритету (4.2.0: `_clients_icons`): Боря истёк, но на связи; Ксюша на паузе; Аня на
    паузе и под блоком администратора."""
    await br_expired(w)
    await P.pause(w, KS_TG, KS, 7)
    assert await P.owner(w, "Аня", ANN_TG) == ANN
    await P.device(w, ANN_TG, ANN, "Телефон Ани")
    await P.pause(w, ANN_TG, ANN, 7)
    await P.block(w, ANN, "admin_silent", None)
    await online(w, BR_TG, BR)


async def br_expired_status(w: World) -> None:
    """Подписка Бори кончилась, такт сроков уже отметил её истёкшей (4.2.0: `_br_expired_status`)."""
    await br_expired(w)
    P.expiry_tick(w)


async def zero_limited(w: World) -> None:
    """Профиль с пределом 100 ГБ без трафика (4.2.0: `_zero_limited`)."""
    await people(w)
    assert await P.owner(w, "Новенькая", 2031, traffic=100 * P.G) == FOREVER


async def _matrix(w: World) -> list[Device]:
    """Четыре профиля матрицы по одному устройству, у каждого 1 ГБ туда и 1 ГБ обратно (опрос кладёт базу до
    прироста); доступ выдан Ане и Гоше."""
    devs = []
    for i, (name, allowed) in enumerate(RF_MATRIX):
        uid = 2020 + i
        pid = await P.owner(w, name, uid)
        assert pid == 3 + i
        if allowed:
            await P.rf(w, uid, pid)
        devs.append(await P.device(w, uid, pid, "Телефон"))
    P.poll(w)
    for dev in devs:
        peer = w.agent.model.peer_of(dev.address)
        peer.rx, peer.tx = peer.rx + P.G, peer.tx + P.G
    return devs


async def rf_matrix_off(w: World) -> None:
    """Матрица без трафика через шлюзы (4.2.0: `_rf_matrix` у профилей без него): доступ развёрнут и выключен,
    шлюзов нет."""
    await A.base(w)
    await A.routing(w, enabled=False)
    await _matrix(w)
    W.at(w, P.NOW)
    P.poll(w)


def rf_matrix_on(*, resolver: bool = True) -> Callable[[Pair], Awaitable[None]]:
    """Матрица без трафика через шлюзы, доступ включён: шлюз «NASPi» подключён после людей (номера устройств — как
    у эталонов); `resolver` — резолвер обвязки стоит на хосте (нет — самопроверка доступа не проходит). Нужно
    `p.sessions()`."""
    async def build(p: Pair) -> None:
        w = p.server.world
        w.agent.model.dnsmasq = resolver
        await A.base(w)
        await A.routing(w)
        await _matrix(w)
        await _gateway(p)
    return build


def rf_matrix_carried(*, enabled: bool) -> Callable[[Pair], Awaitable[None]]:
    """Матрица с трафиком через шлюзы у Веры и Гоши (`RF_GB`): шлюз «NASPi» подключён после людей (номера
    устройств — как у эталонов), трафик — приростом таблицы учёта между опросами. Вере доступ выдали до подключения
    шлюза и отозвали после опроса (учёт ведётся только по устройствам с доступом); выключенный доступ — выключателем после
    месяца трафика. Нужно `p.sessions()`."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.base(w)
        await A.routing(w)
        devs = await _matrix(w)
        revoked = [3 + i for i, (name, allowed) in enumerate(RF_MATRIX) if name in RF_GB and not allowed]
        await w.wire(w.admin, routing_api.Api, "routing", "grants_put", revoked, True)
        await _gateway(p)
        for dev, (name, _allowed) in zip(devs, RF_MATRIX):
            if name in RF_GB:
                w.agent.model.acct.grow(P.G, (RF_GB[name] - 1) * P.G, dev.id)
        W.at(w, w.clock.now() + STEP)
        P.poll(w)
        await w.wire(w.admin, routing_api.Api, "routing", "grants_put", revoked, False)
        if not enabled:
            await w.wire(w.admin, routing_api.Api, "routing", "enabled_put", False)
    return build


async def _gateway(p: Pair) -> None:
    """Шлюз «NASPi» (устройство администратора) подключён сопряжением и несёт трафик; первый опрос со слотом
    ставит таблицу учёта, второй кладёт базу её счётчиков — прирост после него и есть трафик через шлюзы."""
    w = p.server.world
    nas = await P.device(w, w.admin, ADM, A.GATEWAY)
    await WPR.join(p, device=nas.id)
    await WPR.alive(p, uplink=False)
    P.poll(w)
    P.poll(w)


async def carried_late(p: Pair) -> None:
    """Типичная установка, к которой подключили шлюз «NASPi»: устройства людей заведены раньше шлюза (номера —
    как у эталонов 4.2.0), Ксюше выдан доступ через шлюзы, её телефон ходил через них (`RF_UP` + `RF_DN`), он и
    iPhone администратора на связи; администратор писал боту — уведомления мира доходят до снимка. Нужно
    `p.sessions()`."""
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    await A.crowd(w)
    await P.rf(w, KS_TG, KS)
    await _gateway(p)
    w.agent.model.acct.grow(A.RF_UP, A.RF_DN, PHONE)
    for dev in (PHONE, IPHONE):
        got: Device = await w.wire(w.admin, devices_api.Api, "devices", "get", dev)
        w.agent.model.peer_of(got.address).handshake = int(w.clock.now().timestamp())
    W.at(w, w.clock.now() + STEP)
    P.poll(w)
    await W.seen(w, w.admin, "Admin")


async def main_carried(p: Pair) -> None:
    """Главная той же установки с шлюзом (`world_admin.carried`): замер в `NOW`, администратор писал боту."""
    w = p.server.world
    await A.carried(p)
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


async def ks_paused(p: Pair) -> None:
    """Ксюша на своей паузе на неделю (4.2.0: `_ks_paused`)."""
    await carried_late(p)
    await P.pause(p.server.world, KS_TG, KS, 7)


async def ks_blocked_carried(p: Pair) -> None:
    """Ксюша закрыта администратором без уведомления (4.2.0: `_ks_blocked`)."""
    await carried_late(p)
    await P.block(p.server.world, KS, "admin_silent", None)


async def ks_many(p: Pair, *, limit: int = 10) -> None:
    """У Ксюши девять устройств — в карточку не влезают (4.2.0: `_ks_many`); `limit` — её предел мест."""
    await carried_late(p)
    w = p.server.world
    await w.wire(w.admin, users_api.Api, "users", "limit_put", KS, limit, False)
    for name in MORE:
        await P.device(w, KS_TG, KS, name)


async def ks_many_paused(p: Pair) -> None:
    """Девять устройств без предела мест, Ксюша на паузе (4.2.0: `_ks_many_paused`)."""
    await ks_many(p, limit=0)
    await P.pause(p.server.world, KS_TG, KS, 7)


def ks_traffic(limit_gb: int, *, out: bool = False, block: str = "") -> Callable[[Pair], Awaitable[None]]:
    """Предел трафика профиля Ксюши (4.2.0: `_ks(traffic_limit=…)`); `out` — расход уже выше предела, добавка при
    исчерпании выключена, и такт пределов закрыл профиль; `block` — ручная блокировка администратором с этой
    причиной."""
    async def build(p: Pair) -> None:
        await carried_late(p)
        w = p.server.world
        if out:
            await w.wire(w.admin, settings_api.Api, "settings", "set", "limits.traffic_bonus_gb", "0")
        await w.wire(w.admin, traffic_api.Api, "traffic", "limit_profile_put", KS, Bytes(limit_gb * P.G), False)
        if out:
            P.poll(w)
        if block:
            await P.block(w, KS, block, None)
    return build


async def br_lapsed(w: World) -> None:
    """Подписка Бори кончилась вчера, такта сроков ещё не было (4.2.0: `_br_expired`): мир заводится до конца её
    периода, затем часы — на `NOW`. Устройства и номера — как у типичной установки до Бори включительно."""
    W.at(w, LAPSE - P.LEAD)
    await W.admin(w)
    for name in ("iPhone", "MacBook"):
        await P.device(w, w.admin, ADM, name)
    assert await P.owner(w, "Ксюша", KS_TG) == KS
    for name in ("Телефон", "Ноутбук"):
        await P.device(w, KS_TG, KS, name)
    assert await P.owner(w, "Боря", BR_TG, limit=1, kind="month") == BR
    tablet = await P.device(w, BR_TG, BR, "Планшет")
    await P.dates(w, BR, P.NOW - timedelta(days=31), LAPSE)
    P.poll(w)
    peer = w.agent.model.peer_of(tablet.address)
    peer.rx, peer.tx = peer.rx + P.G // 4, peer.tx + P.G // 20
    W.at(w, P.NOW)
    P.poll(w)


async def br_lapsed_status(w: World) -> None:
    """То же после такта сроков: причина `expiry` на профиле и устройствах."""
    await br_lapsed(w)
    P.expiry_tick(w)


__all__ = ["ADM", "ANN", "BR", "FOREVER", "KS", "LAPSE", "MANY", "MORE", "PT", "RF_GB", "RF_MATRIX", "br_expired",
           "br_expired_status", "br_lapsed", "br_lapsed_status", "carried_late", "clients_icons", "ks_blocked",
           "ks_blocked_carried", "ks_many", "ks_many_paused", "ks_paused", "ks_traffic", "main_carried",
           "many_clients", "online", "people", "quiet", "rf_matrix_off", "rf_matrix_on", "rf_matrix_carried", "zero_limited"]
