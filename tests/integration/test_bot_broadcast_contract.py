"""Адресаты объявления с провода класса `bot` (настоящий агент в процессе): `users.recipients` и
экран объявления над ним против прежних выборок базы.

- администратор получает участников набора с привязками: владельцы, держатели их устройств (кроме
  «только владельцы»), каждый один раз; профиль без участника, служебный и несуществующий номер — нет;
- пользователю и держателю чтение закрыто ролью (`denied{role}`), журнала действий оно не пишет;
- экран над агентом даёт те же адреса, тот же признак «есть те, с кем делятся» и тот же порядок
  кандидатов, что прежние выборки (`broadcast_recipients_for_clients`, `broadcast_has_friends`,
  `list_clients` без администратора) — на имени в разном регистре латиницей и кириллицей.

Цена ошибки: объявление не доходит до держателя переданного устройства или уходит
администратору; пользователь узнаёт по проводу, кто ещё на сервере; кнопки выбора стоят не там,
где их привык видеть администратор.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.screens import broadcast as bcv
from awgbot.common import config

pytestmark = pytest.mark.integration

OWNER, OTHER, HOLDER = 6101, 6102, 6103


@pytest.fixture()
def world(services, make_active_client):
    """Администратор (как после старта службы); «Вера» передала «Ноут» держателю; «олег» — без
    передач; «Ждёт» не принял приглашение; «Яна» и «ян» — имена в разном регистре."""
    services.ensure_admin_client()
    vera = make_active_client(name="Вера", tg_id=OWNER)
    oleg = make_active_client(name="олег", tg_id=OTHER)
    laptop = services.add_device(vera.id, "Ноут").device_id
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=HOLDER, tg_name="Артём").ok
    pending = services.create_client("Ждёт", 1, "year", 0).client_id
    make_active_client(name="Bob", tg_id=6104)
    make_active_client(name="alice", tg_id=6105)
    make_active_client(name="Яна", tg_id=6106)
    return services, vera.id, oleg.id, pending


def _agent(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, fn):
    with scope(f"telegram:{uid}", None):
        return await fn()


def _addr(recipient) -> int | None:
    return bcv.address(recipient.bindings)


async def test_the_admin_reads_owners_and_holders_once_each(world):
    services, vera, oleg, pending = world
    agent = _agent(services)
    got = await _as(config.ADMIN_ID, lambda: agent.users.recipients([vera, oleg, pending, 99999], False))
    assert sorted((_addr(r), list(r.owns), r.holds) for r in got) == [
        (OWNER, [vera], False), (OTHER, [oleg], False), (HOLDER, [], True)]
    only = await _as(config.ADMIN_ID, lambda: agent.users.recipients([vera, oleg], True))
    assert sorted(_addr(r) for r in only) == [OWNER, OTHER], "держатель попал в «только владельцы»"


async def test_the_service_profile_is_nobody_s_address(world):
    services, vera, _oleg, _pending = world
    agent = _agent(services)
    service = services.agent.users.service()
    got = await _as(config.ADMIN_ID, lambda: agent.users.recipients([service, vera], True))
    assert [list(r.owns) for r in got] == [[vera]]


@pytest.mark.parametrize("uid", [OWNER, HOLDER])
async def test_a_user_or_a_holder_is_refused_by_role_and_nothing_is_journaled(world, uid):
    services, vera, _oleg, _pending = world
    agent = _agent(services)
    with pytest.raises(ApiError) as e:
        await _as(uid, lambda: agent.users.recipients([vera], False))
    assert (e.value.name, dict(e.value.data)) == ("denied", {"why": "role"})
    with services.agent.kernel.tx() as cur:
        assert cur.execute("SELECT COUNT(*) FROM action_log").fetchone()[0] == 0


async def test_the_screen_over_the_agent_equals_the_old_selections(world):
    services, vera, oleg, pending = world
    db = services.db
    agent = _agent(services)
    found = await _as(config.ADMIN_ID, lambda: bcv.look(agent))
    old = db.list_clients(exclude_tg=config.ADMIN_ID)
    assert [(c.id, c.name, c.tg_id) for c in found.targets] == [(c.id, c.name, c.tg_id) for c in old]
    assert [(c.status, c.effective_period_end is None) for c in found.targets] == [
        (c.status, c.effective_period_end is None) for c in old]
    for sel in ([vera], [oleg], [vera, oleg, pending], [pending]):
        for owners_only in (False, True):
            got = await _as(config.ADMIN_ID, lambda: bcv.look(agent, sel, owners_only=owners_only,
                                                              known=found.targets))
            assert got.tg_ids() == db.broadcast_recipients_for_clients(sel, config.ADMIN_ID, owners_only=owners_only)
        got = await _as(config.ADMIN_ID, lambda: bcv.look(agent, sel, known=found.targets))
        assert got.friends() == db.broadcast_has_friends(sel, config.ADMIN_ID), sel
