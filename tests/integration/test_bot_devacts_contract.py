"""Действия устройств и паузы с провода класса `bot` (настоящий агент в процессе): снятие, перенос,
своя блокировка, приостановка и её снятие, число мест профиля.

- все открыты боту: исполняются, в журнале действий — `telegram:<номер>` нажавшего и цель; повтор
  нажатия под тем же ключом не исполняет второй раз (второй перенос, второе место, вторая пауза);
- держатель снимает переданное ему устройство — и только его (чужое — `denied{owner}`); о снятии
  владельцу говорит агент, событием; повтор снятия — уже не его устройство (права проверяются до
  ключа), второго снятия нет;
- перенос — только администратору (`denied{role}` пользователю); сторонам говорит агент;
- приостановку администратора владелец не снимает (`denied{admin_pause}`), свою — снимает;
- число мест пишет только администратор.

Цена ошибки: действие из чата мимо журнала — кто что сделал, не найти; двойное касание — два
места или перенос, проведённый дважды; держатель, снимающий чужое, — хозяин без права.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.common import config
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.integration

OWNER, HOLDER, OTHER = 5250, 5251, 5252
ADMIN = config.ADMIN_ID
OPS = {"devices.remove", "devices.move", "blocks.device_block", "blocks.device_unblock", "subscription.pause",
       "subscription.resume", "users.limit_put"}


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


@pytest.fixture()
def world(services, make_active_client):
    """Администратор (как после старта службы); владелец с двумя устройствами: «Телефон» у него,
    «Ноут» передан держателю; посторонний со своим устройством."""
    services.ensure_admin_client()
    owner = make_active_client(name="Вера", tg_id=OWNER, device_limit=3, period_kind="year")
    other = make_active_client(name="Олег", tg_id=OTHER, device_limit=1)
    phone = services.add_device(owner.id, "Телефон").device_id
    laptop = services.add_device(owner.id, "Ноут").device_id
    services.add_device(other.id, "Своё")
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=HOLDER, tg_name="Артём").ok
    eventkit.take(services)
    return services, owner, other, phone, laptop


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def test_the_actions_are_open_to_the_bot():
    assert OPS <= serve.BOT_ACTS


async def test_the_holder_removes_the_device_handed_to_him_once_and_the_owner_hears_of_it(fake_awg, world):
    services, _owner, _other, phone, laptop = world
    agent = _client(services)
    gone = await _as(HOLDER, "1:20:a", lambda: agent.devices.remove(laptop, True))
    assert gone.device == laptop and services.db.get_device(laptop) is None
    with pytest.raises(ApiError) as err:
        await _as(HOLDER, "1:20:a", lambda: agent.devices.remove(laptop, True))
    assert (err.value.name, err.value.data.get("why")) == ("denied", "owner")
    assert [r for r in _journal(services) if r[3] == "ok"] == [
        (f"telegram:{HOLDER}", "devices.remove", f"device:{laptop}", "ok")]
    [e] = eventkit.queued(services, ev.evt_device_removed)
    assert (e.variant, e.role) == ("by_holder", "user")
    with pytest.raises(ApiError) as err:
        await _as(HOLDER, "1:21:a", lambda: agent.devices.remove(phone, True))
    assert (err.value.name, err.value.data.get("why")) == ("denied", "owner")
    assert services.db.get_device(phone) is not None


async def test_the_admin_moves_once_under_the_key_and_the_sides_hear_from_the_agent(fake_awg, world):
    services, _owner, other, _phone, laptop = world
    agent = _client(services)
    first = await _as(ADMIN, "1:30:a", lambda: agent.devices.move(laptop, other.id, True, True))
    again = await _as(ADMIN, "1:30:a", lambda: agent.devices.move(laptop, other.id, True, True))
    assert again == first and services.db.get_device(laptop).client_id == other.id
    assert services.db.get_client(other.id).device_limit == 2, "место добавлено один раз"
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.move", f"device:{laptop}", "ok")]
    assert sorted(e.variant for e in eventkit.queued(services, ev.evt_device_reassigned)) == \
        ["from", "holder", "to_with_slot"]


async def test_a_user_moves_nothing(fake_awg, world):
    services, owner, other, phone, _laptop = world
    agent = _client(services)
    with pytest.raises(ApiError) as err:
        await _as(OWNER, "1:31:a", lambda: agent.devices.move(phone, other.id))
    assert (err.value.name, err.value.data.get("why")) == ("denied", "role")
    assert services.db.get_device(phone).client_id == owner.id


async def test_the_own_block_and_unblock_are_journaled_from_the_presser(fake_awg, world):
    services, _owner, _other, phone, _laptop = world
    agent = _client(services)
    await _as(OWNER, "1:40:a", lambda: agent.blocks.device_block(phone, "user", True))
    await _as(OWNER, "1:41:a", lambda: agent.blocks.device_unblock(phone, "user", True))
    assert _journal(services) == [(f"telegram:{OWNER}", "blocks.device_block", f"device:{phone}", "ok"),
                                  (f"telegram:{OWNER}", "blocks.device_unblock", f"device:{phone}", "ok")]


async def test_the_owner_pauses_and_lifts_his_own_pause_but_not_the_admins(fake_awg, world):
    services, owner, _other, _phone, _laptop = world
    agent = _client(services)
    got = await _as(OWNER, "1:50:a", lambda: agent.subscription.pause(owner.id, 3))
    again = await _as(OWNER, "1:50:a", lambda: agent.subscription.pause(owner.id, 3))
    assert again == got and got.reserved_days == 3
    await _as(OWNER, "1:51:a", lambda: agent.subscription.resume(owner.id, "owner"))
    assert not services.db.get_client(owner.id).is_paused
    assert [(a, op, outcome) for a, op, _t, outcome in _journal(services)] == [
        (f"telegram:{OWNER}", "subscription.pause", "ok"), (f"telegram:{OWNER}", "subscription.resume", "ok")]
    services.enter_admin_pause(owner.id, 0)
    with pytest.raises(ApiError) as err:
        await _as(OWNER, "1:52:a", lambda: agent.subscription.resume(owner.id, "owner"))
    assert (err.value.name, err.value.data.get("why")) == ("denied", "admin_pause")


async def test_the_seats_are_written_by_the_admin_only(world):
    services, owner, _other, _phone, _laptop = world
    agent = _client(services)
    await _as(ADMIN, "1:60:a", lambda: agent.users.limit_put(owner.id, 4))
    await _as(ADMIN, "1:60:a", lambda: agent.users.limit_put(owner.id, 4))
    assert services.db.get_client(owner.id).device_limit == 4
    assert _journal(services) == [(f"telegram:{ADMIN}", "users.limit_put", f"profile:{owner.id}", "ok")]
    with pytest.raises(ApiError) as err:
        await _as(OWNER, "1:61:a", lambda: agent.users.limit_put(owner.id, 9))
    assert (err.value.name, err.value.data.get("why")) == ("denied", "role")
