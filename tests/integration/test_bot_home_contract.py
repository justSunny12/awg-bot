"""Операции главной, подписки и добавления устройства пользователя с провода класса `bot` (настоящий агент
в процессе).

- отметка «о скором конце уже предупреждали» — чтение владельца: нет порогов — нет, порог пройден —
  есть; чужой профиль — `denied{owner}`, держателю — `denied{role}`;
- отсрочка и новое устройство — открыты боту: исполняются, в журнале действий — `telegram:<номер>`
  нажавшего и цель `profile:<номер>`; повтор нажатия под тем же ключом второй раз не исполняется;
- чужой профиль — `denied{owner}`, держателю переданного устройства — `denied{role}`.

Цена ошибки: двойное касание «➕ Устройство» заводит два устройства и занимает два места; отсрочка
чужого профиля из чата — подписка сдвинута не тому; действие мимо журнала — кто что сделал, не найти.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope

pytestmark = pytest.mark.integration

OWNER, HOLDER, OTHER = 5250, 5251, 5252


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


@pytest.fixture()
def world(services, make_active_client):
    """Владелец годовой подписки с устройством «Ноут», переданным держателю; посторонний."""
    owner = make_active_client(name="Вера", tg_id=OWNER, period_kind="year", device_limit=3)
    other = make_active_client(name="Олег", tg_id=OTHER)
    laptop = services.add_device(owner.id, "Ноут").device_id
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=HOLDER, tg_name="Артём").ok
    return services, owner, other


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


async def test_the_warning_mark_is_read_by_the_owner_only(world):
    services, owner, other = world
    agent = _client(services)
    assert await _as(OWNER, None, lambda: agent.subscription.warned(owner.id)) is False
    services.db.add_notified(owner.id, 1440)
    assert await _as(OWNER, None, lambda: agent.subscription.warned(owner.id)) is True
    with pytest.raises(ApiError) as e:
        await _as(OWNER, None, lambda: agent.subscription.warned(other.id))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")
    with pytest.raises(ApiError) as e:
        await _as(HOLDER, None, lambda: agent.subscription.warned(owner.id))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")


async def test_grace_and_a_new_device_are_open_to_the_bot_and_journaled_from_the_presser(world):
    services, owner, _other = world
    agent = _client(services)
    assert {"subscription.grace_take", "devices.add"} <= serve.BOT_ACTS
    end_before = services.db.get_client(owner.id).period_end
    end = await _as(OWNER, "1:10:a", lambda: agent.subscription.grace_take(owner.id))
    made = await _as(OWNER, "1:11:b", lambda: agent.devices.add(owner.id, "Планшет"))
    fresh = services.db.get_client(owner.id)
    assert fresh.grace_used == 1 and fresh.period_end != end_before and end
    assert services.db.get_device(made.id).name == "Планшет"
    actor, target = f"telegram:{OWNER}", f"profile:{owner.id}"
    assert _journal(services) == [(actor, "subscription.grace_take", target, "ok"),
                                  (actor, "devices.add", target, "ok")]


async def test_a_repeated_press_adds_one_device(world):
    services, owner, _other = world
    agent = _client(services)
    first = await _as(OWNER, "1:12:c", lambda: agent.devices.add(owner.id, "Планшет"))
    again = await _as(OWNER, "1:12:c", lambda: agent.devices.add(owner.id, "Планшет"))
    assert again == first
    assert [d.name for d in services.db.list_devices(owner.id)].count("Планшет") == 1
    assert [op for _a, op, _t, _o in _journal(services)] == ["devices.add"]


@pytest.mark.parametrize("op", ["grace", "add"])
async def test_a_foreign_profile_is_refused_by_owner_and_the_holder_by_role(world, op):
    services, owner, _other = world
    agent = _client(services)

    def call(profile: int):
        if op == "grace":
            return lambda: agent.subscription.grace_take(profile)
        return lambda: agent.devices.add(profile, "x")

    with pytest.raises(ApiError) as e:
        await _as(OTHER, "1:20:x", call(owner.id))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")
    with pytest.raises(ApiError) as e:
        await _as(HOLDER, "1:21:y", call(owner.id))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert _journal(services) == []
