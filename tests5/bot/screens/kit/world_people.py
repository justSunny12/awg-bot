"""Мир людей для стенда экранов: владельцы, устройства, переданное и чужое в держании, сроки, паузы, пределы и
блоки, трафик месяца — только операциями договоров (по проводу от того, кто вправе, `@internal` — исполнителем).

Время мира идёт вперёд: профиль заводится за `LEAD` до `NOW` эталонов, трафик — двумя опросами (первый кладёт
базу), последний шаг ставит часы на `NOW`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.people import api as people_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import DeviceSwitch
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.proto.types import Bytes

from . import world
from .world import World

YEKT = timezone(timedelta(hours=5))
NOW = datetime(2026, 9, 15, 12, 0, tzinfo=YEKT)        # «сейчас» эталонов 4.2.0
LEAD = timedelta(minutes=10)                           # профиль заводится раньше `NOW`: опросам трафика нужен шаг
G = 1024 ** 3
OTHER = 3000                                           # второй владелец «Петя» (`OTHER_TG` 4.2.0)
GUEST = 2000                                           # держатель «Артём» (`GUEST_TG` 4.2.0)


async def owner(w: World, name: str, uid: int, *, limit: int = 3, kind: str = "year", traffic: int = 0) -> int:
    """Владелец с привязкой чата (4.2.0: `_make` — `create_client` и `activate_client`): профиль от
    администратора, код предъявлен человеком без подписи аккаунта (имя — профильное, как у 4.2.0 без `tg_name`);
    предел трафика профиля — от администратора."""
    made = await world.profile(w, name, limit, kind)
    await world.claim(w, uid, made.invite.code, label="")
    if traffic:
        await w.wire(w.admin, traffic_api.Api, "traffic", "limit_profile_put", made.profile.id, Bytes(traffic), False)
    return made.profile.id


async def device(w: World, uid: int, profile: int, name: str) -> Device:
    """Устройство от владельца (4.2.0: `services.add_device`)."""
    got: Device = await w.wire(uid, devices_api.Api, "devices", "add", profile, name)
    return got


async def invite(w: World, uid: int, dev: Device) -> str:
    """Приглашение другу на устройство выписано и не принято (4.2.0: `make_device_friendly`); ответ — код."""
    got = await w.wire(uid, devices_api.Api, "devices", "handover", dev.id)
    return str(got.code)


async def lend(w: World, uid: int, dev: Device, holder: int, label: str = "") -> None:
    """Устройство передано: код от владельца предъявлен держателем (4.2.0: `_lend` — `activate_friend`);
    `label` — подпись аккаунта держателя (4.2.0: `tg_name` гостя), его имя на главной."""
    await world.claim(w, holder, await invite(w, uid, dev), label=label)


async def remove(w: World, uid: int, dev: Device) -> None:
    """Устройство снято владельцем (4.2.0: `services.delete_device`)."""
    await w.wire(uid, devices_api.Api, "devices", "remove", dev.id)


async def device_limit(w: World, uid: int, dev: Device, limit: int) -> None:
    """Предел трафика устройства от владельца (4.2.0: `update_device_fields(traffic_limit)`)."""
    await w.wire(uid, traffic_api.Api, "traffic", "limit_device_put", dev.id, Bytes(limit))


async def hold(w: World, holder: int) -> None:
    """`holder` держит «Телефон Пети» второго владельца «Петя» (4.2.0: `vasya(holds=True)`)."""
    pid = await owner(w, "Петя", OTHER)
    await lend(w, OTHER, await device(w, OTHER, pid, "Телефон Пети"), holder)


async def alive(w: World) -> None:
    """Замер живости службы AWG от администратора (4.2.0: `server_ok_cached`); лежит ли интерфейс — модель
    хоста (`ServerHost.up`)."""
    await w.wire(w.admin, peers_api.Service, "peers", "alive_refresh")


async def rf(w: World, uid: int, profile: int, *, on: bool = True) -> None:
    """Доступ через шлюзы выдан профилю администратором (4.2.0: `set_routing_allowed`); `on=False` — владелец
    выключил его на всех своих устройствах (`set_routing_devices`)."""
    await w.wire(w.admin, routing_api.Api, "routing", "grants_put", [profile], True)
    if not on:
        subject = await w.wire(uid, routing_api.Api, "routing", "subject", profile)
        await w.wire(uid, routing_api.Api, "routing", "subject_put", profile,
                     [DeviceSwitch(s.device, False) for s in subject.devices])


async def dates(w: World, profile: int, start: datetime, end: datetime | None) -> None:
    """Даты периода как есть (4.2.0: `update_client_fields(period_start, period_end)`)."""
    await world.dates(w, profile, start, end)


def expiry_tick(w: World) -> None:
    """Такт сроков (4.2.0: `check_expiry`): статус, причина `expiry`, отметка «предупреждали»."""
    w.inner("subscription").expiry_tick()


async def pause(w: World, uid: int, profile: int, days: int) -> None:
    """Своя пауза владельца (4.2.0: `enter_pause`)."""
    await w.wire(uid, subscription_api.Api, "subscription", "pause", profile, days)


async def block(w: World, profile: int, reason: str, pause_days: int | None) -> None:
    """Ручная блокировка профиля администратором с приостановкой (4.2.0: `block_client_manual`)."""
    await w.wire(w.admin, people_api.Api, "people", "block", profile, reason, pause_days)


def poll(w: World) -> None:
    """Опрос трафика (4.2.0: `add_traffic_bulk` — по приросту счётчиков пиров модели хоста)."""
    w.inner("traffic").poll()


def limits_tick(w: World) -> None:
    """Такт пределов трафика (4.2.0: `_client_set_block(TRAFFIC_CLIENT)`)."""
    w.inner("traffic").limits_tick()


__all__ = ["G", "GUEST", "LEAD", "NOW", "OTHER", "YEKT", "alive", "block", "dates", "device", "device_limit",
           "expiry_tick", "hold", "invite", "lend", "limits_tick", "owner", "pause", "poll", "remove", "rf"]
