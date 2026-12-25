"""Мир раздела «📱 Устройства» администратора для стенда экранов — только операциями договоров (функции `world`,
`world_people`, `world_admin`). Номера — те же, что у эталонов 4.2.0 (`shots_admin_common.py`,
`shots_admin_devices.py`): порядок заведения фиксирован, и каждая функция сверяет выданные номера.
"""
from __future__ import annotations

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.users import api as users_api

from . import world as W
from . import world_admin as A
from . import world_people as P
from .host import SUBNET
from .world import World

ADM, KS = A.ADM, A.KS
BR = KS + 1                                   # профиль Бори: следом за Ксюшей у типичной установки
KS_TG = 2001
IPHONE, MAC, PHONE, LAPTOP, TABLET, ALIEN = 1, 2, 3, 4, 5, 6   # номера устройств типичной установки
UNMANAGED = 7                                 # «Роутер» администратора без ключа сервера (после типичной установки)
ALIEN_NAME = "app"                            # имя пира без профиля у эталонов 4.2.0
ROUTER = "Роутер"
# двенадцать устройств администратора — список листается (4.2.0: `_admin_many`)
MANY = ("iPhone", "iPad", "MacBook", "Mac mini", "Apple TV", "Android", "Kindle", "Pixel", "ThinkPad", "Steam Deck",
        "Xbox", "Роутер")
SELF_LIMIT = 2                                # предел мест администратора у `self_limited`


async def _get(w: World, device: int) -> Device:
    got: Device = await w.wire(w.admin, devices_api.Api, "devices", "get", device)
    return got


async def people_devices(w: World) -> None:
    """Типичная установка, пир без профиля назван «app» администратором (4.2.0: `_people` — пир заведён на служебном
    профиле с именем «app»)."""
    await A.people(w)
    alien = await _get(w, ALIEN)
    assert alien.foreign and alien.address == f"{SUBNET}.70", "пир без профиля — не шестой"
    await w.wire(w.admin, devices_api.Api, "devices", "rename", ALIEN, ALIEN_NAME)


async def unmanaged(w: World) -> None:
    """Пир у администратора, заведённый мимо бота: ключа у сервера нет — выдавать нечего (4.2.0: `_unmanaged` —
    `create_device(ADM, "Роутер", …, "10.8.1.71")`). Сверка пиров кладёт его в карантин, администратор переводит его
    себе и называет «Роутер»."""
    await A.people(w)
    got = A.quarantined(w, 72, f"{SUBNET}.71")
    assert got == UNMANAGED, f"пир мимо бота — номер {got}, а не {UNMANAGED}"
    await w.wire(w.admin, devices_api.Api, "devices", "move", UNMANAGED, ADM)
    await w.wire(w.admin, devices_api.Api, "devices", "rename", UNMANAGED, ROUTER)


async def admin_one(w: World) -> None:
    """У администратора одно устройство: выдача с главной — сразу, без выбора (4.2.0: `_admin_one`)."""
    await A.base(w)
    assert (await P.device(w, w.admin, ADM, "iPhone")).id == IPHONE
    W.at(w, P.NOW)


async def admin_many(w: World) -> None:
    """Двенадцать устройств у администратора — список листается (4.2.0: `_admin_many` — `_people(admin_devices=…)`);
    люди типичной установки — следом, их номера сдвинуты на десять."""
    await A.base(w)
    await A.crowd(w, admin_devices=MANY)
    assert (await _get(w, len(MANY))).name == MANY[-1]
    assert (await _get(w, len(MANY) + 1)).profile == KS


async def self_limited(w: World) -> None:
    """У профиля администратора (вопреки обыкновению) предел два места, и они заняты (4.2.0: `_self_limited` —
    `update_client_fields(ADM, device_limit=2)`): предел ставит сам администратор, без уведомления."""
    await A.people(w)
    await w.wire(w.admin, users_api.Api, "users", "limit_put", ADM, SELF_LIMIT, False)


async def self_roomy(w: World) -> None:
    """У профиля администратора предел пять мест, занято два."""
    await A.people(w)
    await w.wire(w.admin, users_api.Api, "users", "limit_put", ADM, 5, False)


async def ks_friend_pending(w: World) -> None:
    """Ксюша отдала «Ноутбук» другу, тот ещё не принял приглашение (4.2.0: `_ks_friend_pending` —
    `make_device_friendly(LAPTOP)`)."""
    await A.people(w)
    await P.invite(w, KS_TG, await _get(w, LAPTOP))


async def dev_blocked(w: World) -> None:
    """Телефон Ксюши закрыт администратором с уведомлением (4.2.0: `_dev_blocked` —
    `block_device_manual(PHONE, ADMIN_NOTIFIED)`)."""
    await A.people(w)
    await w.wire(w.admin, blocks_api.Api, "blocks", "device_block", PHONE, "admin_notified")


async def dev_blocked_twice(w: World) -> None:
    """Две ручные причины на телефоне Ксюши: блок администратора и её собственный — снимать по выбору (4.2.0:
    `_dev_blocked_twice` — `ADMIN_NOTIFIED` и `USER`)."""
    await dev_blocked(w)
    await w.wire(KS_TG, blocks_api.Api, "blocks", "device_block", PHONE, "user")


__all__ = ["ALIEN", "ALIEN_NAME", "BR", "IPHONE", "KS_TG", "LAPTOP", "MAC", "MANY", "PHONE", "ROUTER", "SELF_LIMIT",
           "TABLET", "UNMANAGED", "admin_many", "admin_one", "dev_blocked", "dev_blocked_twice", "ks_friend_pending",
           "people_devices", "self_limited", "self_roomy", "unmanaged"]
