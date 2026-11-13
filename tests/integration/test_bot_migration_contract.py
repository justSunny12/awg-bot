"""Переезд профилей с провода класса `bot` (настоящий агент в процессе).

- включение, отмена, завершение и имя интерфейса, ставшего основным, открыты боту: исполняются, в
  журнале действий — `telegram:<номер>` нажавшего; повтор нажатия под тем же ключом не исполняется
  второй раз;
- пользователю (не администратору) — `denied{role}`, тело не тронуто;
- двойники, пережившие отмену, читаются по именам одним чтением;
- отказ резерва несёт имя второго сервера, отказ отмены переезда, затеянного сменой ядра, — поколение;
  слова бота из них — прежние слова тела.

Цена ошибки: включение переезда из чата мимо журнала — кто начал, не найти; двойное касание —
второй заход включения; пользователь, начавший или завершивший переезд, — чужие устройства
перестают работать по его нажатию.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.migration import model as mm
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.errors import error_text
from awgbot.common import config
from tests.integration._migration_common import _seen, _twin

pytestmark = pytest.mark.integration

USER = 7301


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, fn):
    with scope(f"telegram:{uid}", key):
        return await fn()


@pytest.fixture()
def world(services, mig, make_active_client):
    services.ensure_admin_client()
    c = make_active_client(name="Вера", tg_id=USER)
    dev = services.add_device(c.id, "Телефон").device_id
    _seen(services, dev, ago_days=0)
    return services, dev


def test_the_lever_actions_are_open_to_the_bot():
    assert {"migration.start", "migration.cancel", "migration.finish", "migration.promoted_pop"} <= serve.BOT_ACTS
    assert "migration.prepare" not in serve.BOT_ACTS


async def test_start_and_cancel_from_the_chat_are_journaled_from_the_presser(world):
    services, _dev = world
    agent = _client(services)
    admin = config.ADMIN_ID
    started = await _as(admin, "1:10:a", agent.migration.start)
    assert started.started and services.migration_running()
    repeat = await _as(admin, "1:10:a", agent.migration.start)
    assert repeat == started, "повтор под тем же ключом — прежний исход"
    assert await _as(admin, "1:11:b", agent.migration.cancel) == 0
    assert not services.migration_running()
    actor = f"telegram:{admin}"
    assert _journal(services) == [(actor, "migration.start", "ok"), (actor, "migration.cancel", "ok")]


async def test_finish_and_the_promoted_interface_from_the_chat(world, monkeypatch):
    from awgbot.common import settings
    services, dev = world
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)
    services.migration_start()
    _seen(services, _twin(services, dev).id, ago_days=0)
    agent = _client(services)
    admin = config.ADMIN_ID
    done = await _as(admin, "1:20:a", agent.migration.finish)
    assert done.pairs == 1 and done.failed == [] and done.dropped == []
    assert await _as(admin, "1:21:b", agent.migration.promoted_pop) == config.MIGRATION_INTERFACE
    assert await _as(admin, "1:22:c", agent.migration.promoted_pop) == "", "имя интерфейса — один раз"
    assert [op for _a, op, _o in _journal(services)] == ["migration.finish", "migration.promoted_pop",
                                                        "migration.promoted_pop"]


@pytest.mark.parametrize("op", ["start", "cancel", "finish", "promoted_pop"])
async def test_a_user_is_refused_by_role(world, op):
    services, _dev = world
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(USER, "1:30:x", getattr(agent.migration, op))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert not services.migration_running() and _journal(services) == []


async def test_the_orphans_read_by_names(world):
    services, dev = world
    services.migration_start()
    _seen(services, _twin(services, dev).id, ago_days=0)
    services.agent.migration._cancel()
    agent = _client(services)
    got = await _as(config.ADMIN_ID, None, agent.migration.orphan_names)
    assert got == [mm.DeviceName(profile="Вера", device="Телефон")]
    assert [(p, d) for p, d in services.migration_orphan_rows()] == [(n.profile, n.device) for n in got]


@pytest.mark.parametrize("away", [True, False])
async def test_the_reserve_refusal_names_the_peer_in_the_former_words(world, monkeypatch, away):
    from awgbot.agent.kernel.transit import ServiceError
    from awgbot.agent.reserve.move import away as rsv_away
    services, _dev = world
    template = rsv_away.AWAY_REFUSED if away else rsv_away.HOSTING_REFUSED
    said = template.format(name="Beta")

    def refuse():
        raise ServiceError(said)
    monkeypatch.setattr(services, "reserve_paired", lambda: True, raising=False)
    monkeypatch.setattr(services, "reserve_refuse_if_away", refuse, raising=False)
    monkeypatch.setattr(services, "reserve_away", lambda: away, raising=False)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: "Beta", raising=False)
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(config.ADMIN_ID, "1:40:a", agent.migration.start)
    assert e.value.data == {"why": "reserve_away" if away else "reserve_hosting", "peer": "Beta"}
    assert error_text(e.value) == said, "слова отказа резерва — прежние"
    assert not services.migration_running()


async def test_cancelling_a_kernel_driven_migration_names_the_generation(world, monkeypatch):
    from awgbot.infra import awglock
    services, _dev = world
    services.migration_start()
    monkeypatch.setattr(awglock, "target_generation", lambda: 3)
    monkeypatch.setattr(awglock, "applied_generation", lambda: 2)
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(config.ADMIN_ID, "1:50:a", agent.migration.cancel)
    assert e.value.data == {"why": "blocked", "blocked": "generation", "generation": 3}
    assert error_text(e.value) == services.migration_blocked_reason(), "слова — те же, что у причины тела"
    assert services.migration_running(), "переезд, затеянный сменой ядра, отменён"
