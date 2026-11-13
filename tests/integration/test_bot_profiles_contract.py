"""Операции экранов профиля у администратора с провода класса `bot` (настоящий агент в процессе).

- новое приглашение профилю открыто боту: исполняется, в журнале действий — `telegram:<номер>`
  администратора и цель `profile:<номер>`; повтор нажатия под тем же ключом второй код не выпускает;
  предъявленному приглашению — `failed{active}`;
- права актора: пользователь нового приглашения не выпускает (`denied{role}`) и чужого профиля не
  читает (`denied{owner}`);
- чтения экранов профиля (профиль, срок, трафик, места, остаток, устройства и их стороны) администратор
  делает одной пачкой над чужим профилем.

Цена ошибки: действие из чата мимо журнала — кто перевыпустил приглашение, не найти; двойное касание —
второй код вместо первого, первая ссылка у человека перестаёт работать; пользователь, выпускающий
приглашения, — чужой профиль в его руках.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.common import config

pytestmark = pytest.mark.integration

USER, OTHER = 5250, 5251


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


@pytest.fixture()
def world(services, make_active_client):
    """Администратор; пользователь с устройством, переданным другу; профиль, ждущий приглашения."""
    services.ensure_admin_client()
    user = make_active_client(name="Вера", tg_id=USER)
    laptop = services.add_device(user.id, "Ноут").device_id
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=OTHER, tg_name="Артём").ok
    pending = services.create_client("Ксюша", 2, "month").client_id
    return services, user, pending, laptop


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def test_a_new_invite_is_open_to_the_bot_and_journaled_from_the_admin(world):
    services, _user, pending, _laptop = world
    agent = _client(services)
    assert "users.invite" in serve.BOT_ACTS and "users.invite" not in serve.ACTS
    first = await _as(config.ADMIN_ID, "1:10:a", lambda: agent.users.invite(pending))
    again = await _as(config.ADMIN_ID, "1:11:b", lambda: agent.users.invite(pending))
    assert first.code != again.code
    target = f"profile:{pending}"
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "users.invite", target, "ok")] * 2


async def test_a_repeated_press_does_not_issue_a_second_invite(world):
    services, _user, pending, _laptop = world
    agent = _client(services)
    first = await _as(config.ADMIN_ID, "1:12:c", lambda: agent.users.invite(pending))
    repeat = await _as(config.ADMIN_ID, "1:12:c", lambda: agent.users.invite(pending))
    assert repeat == first                                       # повтор не исполнен: прежний исход
    assert [op for _a, op, _t, _o in _journal(services)] == ["users.invite"]


async def test_a_claimed_invite_is_refused_as_active(world):
    services, user, _pending, _laptop = world
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(config.ADMIN_ID, "1:13:d", lambda: agent.users.invite(user.id))
    assert (e.value.name, e.value.data.get("why")) == ("failed", "active")


async def test_a_user_neither_invites_nor_reads_a_foreign_profile(world):
    services, user, pending, _laptop = world
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(USER, "1:20:x", lambda: agent.users.invite(pending))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    for read in (agent.users.get, agent.subscription.get, agent.traffic.month):
        with pytest.raises(ApiError) as e:
            await _as(USER, None, lambda r=read: r(pending))
        assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")
    assert _journal(services) == []


async def test_the_admin_reads_a_profile_screen_in_one_batch(world):
    services, user, _pending, laptop = world
    agent = _client(services)
    got = await _as(config.ADMIN_ID, None, lambda: agent.batch(
        agent.users.get.call(user.id), agent.subscription.get.call(user.id), agent.traffic.month.call(user.id),
        agent.devices.count.call(user.id), agent.subscription.remaining.call(user.id),
        agent.devices.list.call(user.id, 0, 200)))
    profile, sub, usage, seats, _left, page = got
    assert (profile.name, profile.admin, sub.profile, usage.profile, seats) == ("Вера", False, user.id, user.id, 1)
    assert [d.id for d in page.items] == [laptop] and page.items[0].holder is not None
    parties = await _as(config.ADMIN_ID, None, lambda: agent.devices.parties(laptop))
    assert parties.holder is not None and parties.holder.name == "Артём"
    admin = await _as(config.ADMIN_ID, None, lambda: agent.users.get(services.admin_client().id))
    assert admin.admin is True
