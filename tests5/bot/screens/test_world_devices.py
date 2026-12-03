"""Миры раздела «📱 Устройства»: каждый собирается операциями договоров на стенде сервера, и номера, имена,
владельцы и признаки устройств — те, на которые опираются эталоны 4.2.0.

Цена ошибки: мир с чужим номером устройства всплывает расхождением эталона в сценарии другого раздела, где мир уже
не поправить; мир, который агент молча собрал иначе, снимает экран не того состояния.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.users import api as users_api
from tests5.bot.screens.kit import world_devices as D
from tests5.bot.screens.kit.host import SUBNET
from tests5.bot.screens.kit.shots import stand
from tests5.bot.screens.kit.world import World


async def _read(w: World, api: type, module: str, op: str, *args: Any) -> Any:
    return await w.wire(w.admin, api, module, op, *args)


async def _devices(w: World, profile: int) -> list[tuple[int, str]]:
    got = await _read(w, devices_api.Api, "devices", "list", profile)
    return [(d.id, str(d.name)) for d in got.items]


async def test_the_typical_devices_keep_the_reference_numbers_and_the_foreign_peer_is_named(tmp_path, monkeypatch,
                                                                                         sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.people_devices(s.world)
        w = s.world
        assert await _devices(w, D.ADM) == [(D.IPHONE, "iPhone"), (D.MAC, "MacBook")]
        assert await _devices(w, D.KS) == [(D.PHONE, "Телефон"), (D.LAPTOP, "Ноутбук")]
        assert await _devices(w, D.BR) == [(D.TABLET, "Планшет")]
        alien = await _read(w, devices_api.Api, "devices", "get", D.ALIEN)
        service = await _read(w, users_api.Api, "users", "service")
        assert (alien.name, alien.profile, alien.foreign) == (D.ALIEN_NAME, service, True)


async def test_the_unmanaged_router_is_the_admins_seventh_device_without_a_key(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.unmanaged(s.world)
        got = await _read(s.world, devices_api.Api, "devices", "get", D.UNMANAGED)
        assert (got.name, got.profile, got.keyed, got.address) == (D.ROUTER, D.ADM, False, f"{SUBNET}.71")
        assert await _devices(s.world, D.ADM) == [(D.IPHONE, "iPhone"), (D.MAC, "MacBook"), (D.UNMANAGED, D.ROUTER)]


async def test_both_quarantined_peers_carry_the_server_key_and_sit_in_the_interface(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.unmanaged(s.world)
        model, devices = s.world.agent.model, s.world.inner("devices")
        shared = model.psk()
        for device, last in ((D.ALIEN, 70), (D.UNMANAGED, 71)):
            assert devices.secret(device).preshared_key == shared, f"карантинный .{last} — не с общим ключом сервера"
            assert model.peer_of(f"{SUBNET}.{last}").psk == shared, f"пира .{last} в модели интерфейса нет"


async def test_the_admin_with_one_device_has_only_the_iphone(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.admin_one(s.world)
        assert await _devices(s.world, D.ADM) == [(D.IPHONE, "iPhone")]
        assert await _read(s.world, devices_api.Api, "devices", "unassigned") == []


async def test_the_admin_with_many_devices_has_twelve_in_order_and_the_people_follow(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.admin_many(s.world)
        assert await _devices(s.world, D.ADM) == list(enumerate(D.MANY, 1))
        assert [n for _, n in await _devices(s.world, D.KS)] == ["Телефон", "Ноутбук"]


async def test_the_self_limited_admin_has_both_seats_taken(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.self_limited(s.world)
        seat = await _read(s.world, devices_api.Api, "devices", "seats", D.ADM)
        assert (seat.used, seat.limit, seat.free) == (2, D.SELF_LIMIT, False)


async def test_the_laptop_of_ksusha_waits_for_a_friend(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.ks_friend_pending(s.world)
        got = await _read(s.world, devices_api.Api, "devices", "get", D.LAPTOP)
        assert (got.name, got.profile, got.handover, got.holder) == ("Ноутбук", D.KS, True, None)


async def test_the_phone_of_ksusha_is_closed_by_the_admin_and_then_by_herself(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.dev_blocked(s.world)
        once = await _read(s.world, blocks_api.Api, "blocks", "device", D.PHONE)
        assert once.reasons == ["admin_notified"]
        await s.world.wire(D.KS_TG, blocks_api.Api, "blocks", "device_block", D.PHONE, "user")
        twice = await _read(s.world, blocks_api.Api, "blocks", "device", D.PHONE)
        assert sorted(twice.reasons) == ["admin_notified", "user"]
        assert (await _read(s.world, devices_api.Api, "devices", "get", D.PHONE)).name == "Телефон"


async def test_the_twice_blocked_world_is_the_blocked_one_plus_the_owners_reason(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await D.dev_blocked_twice(s.world)
        got = await _read(s.world, blocks_api.Api, "blocks", "device", D.PHONE)
        assert sorted(got.reasons) == ["admin_notified", "user"]
