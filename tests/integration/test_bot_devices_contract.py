"""Операции карточки устройства пользователя с провода класса `bot` (настоящий агент в процессе).

- имя, код передачи, его перевыпуск и предел трафика своего устройства — открыты боту: исполняются,
  в журнале действий — `telegram:<номер>` нажавшего и цель `device:<номер>`; повтор нажатия под тем
  же ключом не исполняет второй раз;
- права актора: чужое устройство — `denied{owner}`, держателю переданного — `denied{role}`; стороны
  устройства и предел владельца держатель читает только у переданного ему;
- держатель читает свой профиль-держатель (профиль, срок, расход месяца) — и не профиль владельца.

Цена ошибки: действие из чата мимо журнала — кто что сделал, не найти; двойное касание — второй код
передачи вместо первого; держатель, правящий имя или предел чужого, — хозяин без права.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope

pytestmark = pytest.mark.integration

OWNER, HOLDER, OTHER = 5150, 5151, 5152
GB = 1 << 30


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


@pytest.fixture()
def world(services, make_active_client):
    """Владелец с двумя устройствами: «Телефон» у него, «Ноут» передан держателю; посторонний."""
    owner = make_active_client(name="Вера", tg_id=OWNER)
    make_active_client(name="Олег", tg_id=OTHER)
    phone = services.add_device(owner.id, "Телефон").device_id
    laptop = services.add_device(owner.id, "Ноут").device_id
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=HOLDER, tg_name="Артём").ok
    return services, owner, phone, laptop


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


async def test_the_card_actions_are_open_to_the_bot_and_journaled_from_the_presser(world):
    services, _owner, phone, _laptop = world
    agent = _client(services)
    assert {"devices.rename", "devices.handover", "devices.handover_regenerate",
            "traffic.limit_device_put"} <= serve.BOT_ACTS
    await _as(OWNER, "1:10:a", lambda: agent.devices.rename(phone, "Айфон"))
    first = await _as(OWNER, "1:11:b", lambda: agent.devices.handover(phone))
    again = await _as(OWNER, "1:12:c", lambda: agent.devices.handover_regenerate(phone))
    await _as(OWNER, "1:13:d", lambda: agent.traffic.limit_device_put(phone, 10 * GB))
    assert again.code != first.code
    dev = services.db.get_device(phone)
    assert dev.name == "Айфон" and dev.traffic_limit == 10 * GB and dev.friend_status == "pending"
    actor, target = f"telegram:{OWNER}", f"device:{phone}"
    assert _journal(services) == [(actor, "devices.rename", target, "ok"), (actor, "devices.handover", target, "ok"),
                                  (actor, "devices.handover_regenerate", target, "ok"),
                                  (actor, "traffic.limit_device_put", target, "ok")]


async def test_a_repeated_press_does_not_issue_a_second_code(world):
    services, _owner, phone, _laptop = world
    agent = _client(services)
    await _as(OWNER, "1:11:b", lambda: agent.devices.handover(phone))
    first = await _as(OWNER, "1:12:c", lambda: agent.devices.handover_regenerate(phone))
    repeat = await _as(OWNER, "1:12:c", lambda: agent.devices.handover_regenerate(phone))
    assert [op for _a, op, _t, _o in _journal(services)] == ["devices.handover", "devices.handover_regenerate"]
    assert repeat == first                                       # повтор не исполнен: прежний исход
    assert services.db.get_device(phone).friend_status == "pending"


@pytest.mark.parametrize("op", ["rename", "handover", "handover_regenerate", "limit"])
async def test_a_foreign_device_is_refused_by_owner_and_a_held_one_by_role(world, op):
    services, _owner, phone, laptop = world
    agent = _client(services)

    def call(device: int):
        if op == "rename":
            return lambda: agent.devices.rename(device, "x")
        if op == "limit":
            return lambda: agent.traffic.limit_device_put(device, GB)
        return lambda: getattr(agent.devices, op)(device)

    with pytest.raises(ApiError) as e:
        await _as(OTHER, "1:20:x", call(phone))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")
    with pytest.raises(ApiError) as e:
        await _as(HOLDER, "1:21:y", call(laptop))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert _journal(services) == []


async def test_the_holder_reads_the_sides_and_owner_limit_of_the_held_device_only(world):
    services, owner, phone, laptop = world
    services.set_client_traffic_limit(owner.id, 50 * GB)
    agent = _client(services)
    parties = await _as(HOLDER, None, lambda: agent.devices.parties(laptop))
    assert parties.owner.name == "Вера" and parties.holder is not None and parties.holder.name == "Артём"
    assert [(b.provider, b.subject) for b in parties.owner.bindings][:1] == [("telegram", str(OWNER))]
    assert await _as(HOLDER, None, lambda: agent.traffic.owner_limit(laptop)) == 50 * GB
    for read in (lambda: agent.devices.parties(phone), lambda: agent.traffic.owner_limit(phone)):
        with pytest.raises(ApiError) as e:
            await _as(HOLDER, None, read)
        assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")


async def test_the_holder_reads_his_holder_profile_but_not_the_owner_profile(world):
    services, owner, _phone, _laptop = world
    agent = _client(services)
    who = await _as(HOLDER, None, lambda: agent.access.whoami())
    assert who.profile is None and who.holder is not None
    mine = await _as(HOLDER, None, lambda: agent.batch(
        agent.users.get.call(who.holder), agent.subscription.get.call(who.holder), agent.traffic.month.call(who.holder)))
    assert mine[0].id == who.holder and mine[0].kind == "guest"
    for read in (agent.users.get, agent.subscription.get, agent.traffic.month):
        with pytest.raises(ApiError) as e:
            await _as(HOLDER, None, lambda r=read: r(owner.id))
        assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")


async def test_the_owner_lists_the_devices_handed_to_his_profile(world, make_active_client):
    """Пользователь, которому передали устройство, держит его своим профилем: перечень переданного
    профилю ему открыт, чужому профилю — нет."""
    services, owner, phone, _laptop = world
    taker = make_active_client(name="Пётр", tg_id=5153)
    assert services.activate_friend(services.make_device_friendly(phone), tg_id=5153).ok
    agent = _client(services)
    held = await _as(5153, None, lambda: agent.devices.held(taker.id))
    assert [d.id for d in held] == [phone]
    with pytest.raises(ApiError) as e:
        await _as(5153, None, lambda: agent.devices.held(owner.id))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")
