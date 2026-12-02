"""Мир раздела «👥 Профили» для стенда экранов — только операциями договоров (функции `world`, `world_people`,
`world_admin`). Номера — те же, что у эталонов 4.2.0 (`shots_admin_common.py`): порядок заведения фиксирован, и
каждая функция сверяет выданные номера.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Awaitable, Callable

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device

from . import world as W
from . import world_admin as A
from . import world_people as P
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


def rf_matrix(*, enabled: bool) -> Callable[[World], Awaitable[None]]:
    """Четыре профиля по одному устройству, у каждого 1 ГБ туда и 1 ГБ обратно; доступ через шлюзы развёрнут и
    включён (`enabled`) или выключен, выдан Ане и Гоше (4.2.0: `_rf_matrix` без трафика через шлюзы — учёта его у
    модели хоста нет)."""
    async def build(w: World) -> None:
        await A.base(w)
        await A.routing(w, enabled=enabled)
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
        W.at(w, P.NOW)
        P.poll(w)
    return build


__all__ = ["FOREVER", "RF_MATRIX", "br_expired_status", "rf_matrix", "zero_limited","ADM", "ANN", "BR", "KS", "MANY", "PT", "br_expired", "clients_icons", "ks_blocked", "many_clients",
           "online", "people", "quiet"]
