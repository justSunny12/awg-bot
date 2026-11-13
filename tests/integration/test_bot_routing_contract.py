"""Доступ через шлюзы с провода класса `bot` (настоящий агент в процессе): чтения экранов и действия
раздела профиля.

- чтения экранов (`shown`, `panel`, `grantable`, `admin_shown`, `params`) отдают ровно то, что прежний
  слой давал экранам на той же базе;
- переключатели субъекта, личный список — открыты боту: исполняются, в журнале действий —
  `telegram:<номер>` нажавшего и цель `profile:<номер>`; повтор под тем же ключом не исполняет второй раз;
- права: пользователь — свой раздел, держатель — свой профиль-держатель (не профиль владельца),
  администратор — любой; устройство чужого субъекта в пачке — `denied{owner}` до записи; что видит
  администратор (кому разрешить, главная, «⚙️ Параметры») — только ему.

Цена ошибки: экран над агентом, показывающий не то, что прежний, — люди видят выключенным включённое;
пачка с чужим устройством — доступ через шлюзы на чужом устройстве; действие мимо журнала — не найти,
кто включил.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.routing.model import DeviceSwitch
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.common import config

pytestmark = pytest.mark.integration

OWNER, HOLDER, OTHER = 5250, 5251, 5252


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


@pytest.fixture()
def world(services, make_active_client):
    """Администратор с профилем; владелец с разрешением: «Телефон» у него, «Ноут» передан держателю;
    посторонний без разрешения."""
    services.ensure_admin_client()
    owner = make_active_client(name="Вера", tg_id=OWNER)
    services.set_routing_allowed(owner.id, True)
    other = make_active_client(name="Олег", tg_id=OTHER)
    phone = services.add_device(owner.id, "Телефон").device_id
    laptop = services.add_device(owner.id, "Ноут").device_id
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=HOLDER, tg_name="Артём").ok
    services.routing_add_domains(owner.id, "ozon.ru")
    holder = services.db.get_client_by_tg(HOLDER)
    return services, services.db.get_client(owner.id), other, holder, phone, laptop


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


# ── чтения — те же, что прежние ──────────────────────────────────────────────

async def test_the_screen_reads_answer_what_the_old_layer_gave(world):
    services, owner, other, holder, phone, laptop = world
    agent = _client(services)
    admin = services.admin_client()
    for uid, client in ((OWNER, owner), (HOLDER, holder), (config.ADMIN_ID, admin), (config.ADMIN_ID, other)):
        shown = await _as(uid, None, lambda c=client: agent.routing.shown(c.id))
        visible = services.routing_client_visible(client)
        assert shown.visible == visible, client.name
        assert (shown.on, shown.total) == services.routing_device_counts(client.id), client.name
        assert shown.ok == services.routing_health_for_client(client), client.name
        panel = await _as(uid, None, lambda c=client: agent.routing.panel(c.id))
        assert panel.visible == visible and list(panel.domains) == services.routing_domains(client.id)
        assert [(s.device, s.name, s.on, s.held) for s in panel.devices] == [
            (d.id, d.name, bool(d.routing_on), d.is_lent) for d in services.routing_devices(client.id)]
        assert [(x.device, x.holder) for x in panel.lent] == [
            (d.id, d.holder_client_id) for d in services.routing_lent_out(client.id)]
        assert panel.link_ok == services.routing_link_ok()
    grant = await _as(config.ADMIN_ID, None, lambda: agent.routing.grantable())
    assert [(g.profile, g.name, g.allowed) for g in grant] == [
        (c.id, c.name, bool(c.routing_allowed)) for c in services.routing_grantable_clients()]
    main = await _as(config.ADMIN_ID, None, lambda: agent.routing.admin_shown())
    assert main.visible == services.routing_client_visible(admin)
    assert main.ok == services.routing_health_for_client(admin)
    old = services.routing_admin_status() if main.ok is not None else None
    assert (main.line is None) == (old is None)
    params = await _as(config.ADMIN_ID, None, lambda: agent.routing.params())
    info, lists = services.routing_monitor_info(), services.routing_lists_info()
    assert (params.probe_seconds, params.window, params.need, params.availability, params.standby_minutes,
            params.interval_minutes, params.failover) == (info["probe_seconds"], info["window"], info["need"],
                                                          info["availability"], info["standby_minutes"],
                                                          info["interval_minutes"], info["failover"])
    assert (params.lists_count, params.lists_every_hours, params.lists_sources) == (
        lists["count"], lists["every_hours"], lists["sources"])


async def test_the_holder_section_holds_the_lent_device_and_the_owner_sees_it_lent(world):
    services, owner, _other, holder, phone, laptop = world
    agent = _client(services)
    mine = await _as(HOLDER, None, lambda: agent.routing.panel(holder.id))
    assert [(s.device, s.owner, s.held) for s in mine.devices] == [(laptop, owner.id, True)]
    his = await _as(OWNER, None, lambda: agent.routing.panel(owner.id))
    assert [s.device for s in his.devices] == [phone] and [x.device for x in his.lent] == [laptop]


# ── действия ─────────────────────────────────────────────────────────────────

async def test_the_section_acts_are_open_to_the_bot_and_journaled_from_the_presser(world):
    services, owner, _other, _holder, phone, _laptop = world
    agent = _client(services)
    assert {"routing.subject_put", "routing.domains_add", "routing.domain_remove",
            "routing.domains_clear"} <= serve.BOT_ACTS
    assert await _as(OWNER, "1:30:a", lambda: agent.routing.subject_put(
        owner.id, [DeviceSwitch(device=phone, on=False)])) == 1
    got = await _as(OWNER, "1:31:b", lambda: agent.routing.domains_add(owner.id, ["mail.example.com x"]))
    assert list(got.added) == ["mail.example.com"] and [(r.entry, r.why) for r in got.refused] == [("x", "format")]
    assert await _as(OWNER, "1:32:c", lambda: agent.routing.domain_remove(owner.id, "ozon.ru")) is True
    assert await _as(OWNER, "1:33:d", lambda: agent.routing.domains_clear(owner.id)) == 1
    assert services.db.get_device(phone).routing_on == 0 and services.routing_domains(owner.id) == []
    actor, target = f"telegram:{OWNER}", f"profile:{owner.id}"
    assert _journal(services) == [(actor, "routing.subject_put", target, "ok"),
                                  (actor, "routing.domains_add", target, "ok"),
                                  (actor, "routing.domain_remove", target, "ok"),
                                  (actor, "routing.domains_clear", target, "ok")]


async def test_a_repeated_apply_is_not_executed_twice(world, monkeypatch):
    services, owner, _other, _holder, phone, _laptop = world
    agent = _client(services)
    runs: list[int] = []
    real = services.agent.routing.set_routing_devices
    monkeypatch.setattr(services.agent.routing, "set_routing_devices", lambda changes: runs.append(1) or real(changes))
    first = await _as(OWNER, "1:40:a", lambda: agent.routing.subject_put(owner.id, [DeviceSwitch(phone, False)]))
    again = await _as(OWNER, "1:40:a", lambda: agent.routing.subject_put(owner.id, [DeviceSwitch(phone, False)]))
    assert (first, again, len(runs)) == (1, 1, 1)
    assert [op for _a, op, _t, _o in _journal(services)] == ["routing.subject_put"]


async def test_a_device_of_another_subject_in_the_batch_is_refused_before_any_write(world):
    services, owner, _other, holder, phone, laptop = world
    agent = _client(services)
    # владелец — своё переданное (его субъект — держатель); держатель — чужое у владельца
    for uid, subject, batch in ((OWNER, owner.id, [DeviceSwitch(phone, False), DeviceSwitch(laptop, False)]),
                                (HOLDER, holder.id, [DeviceSwitch(laptop, False), DeviceSwitch(phone, False)])):
        with pytest.raises(ApiError) as e:
            await _as(uid, None, lambda s=subject, b=batch: agent.routing.subject_put(s, b))
        assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")
    assert (services.db.get_device(phone).routing_on, services.db.get_device(laptop).routing_on) == (1, 1)


async def test_the_holder_switches_and_lists_on_his_holder_profile(world):
    services, owner, _other, holder, _phone, laptop = world
    agent = _client(services)
    assert await _as(HOLDER, "1:50:a", lambda: agent.routing.subject_put(holder.id, [DeviceSwitch(laptop, False)])) == 1
    await _as(HOLDER, "1:51:b", lambda: agent.routing.domains_add(holder.id, ["kino.example.com"]))
    assert services.routing_domains(holder.id) == ["kino.example.com"]
    assert services.db.get_device(laptop).routing_on == 0


@pytest.mark.parametrize("read", ["panel", "shown", "domains"])
async def test_a_foreign_section_is_refused_by_owner(world, read):
    services, owner, other, holder, _phone, _laptop = world
    agent = _client(services)
    for uid, target in ((OTHER, owner.id), (HOLDER, owner.id), (OWNER, holder.id)):
        with pytest.raises(ApiError) as e:
            await _as(uid, None, lambda t=target: getattr(agent.routing, read)(t))
        assert (e.value.name, e.value.data.get("why")) == ("denied", "owner"), (uid, target)
    # администратор — любой
    await _as(config.ADMIN_ID, None, lambda: getattr(agent.routing, read)(other.id))


@pytest.mark.parametrize("read", ["grantable", "admin_shown", "params"])
async def test_what_the_admin_sees_is_closed_to_the_user(world, read):
    services = world[0]
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(OWNER, None, lambda: getattr(agent.routing, read)())
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")


async def test_the_batch_without_a_subject_stays_closed_to_the_bot(world):
    services, _owner, _other, _holder, phone, _laptop = world
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(config.ADMIN_ID, None, lambda: agent.routing.devices_put([DeviceSwitch(phone, False)]))
    assert e.value.name == "unknown_op"                  # боту такого действия нет вовсе
