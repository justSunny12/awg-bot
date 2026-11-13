"""Предъявление кода с провода класса `bot` (настоящий агент в процессе): приглашение, код передачи,
код администратора — одним действием `identity.claim` от `telegram:<номер>`.

- открыто боту; в журнале действий — аккаунт предъявившего; повтор под тем же ключом второй раз не
  предъявляет (ответ — прежний, строка журнала одна);
- код передачи: подпись предъявления — имя нового профиля-держателя и подпись его привязки;
  устройство с доступом через шлюзы — наборы сводятся один раз и уже после коммита;
- держатель по приглашению становится владельцем: устройства переезжают, наборы — один раз после
  коммита; отказ сведения предъявление не отменяет;
- код администратора: файл окружения за новой основной привязкой сводит агент после коммита; его
  отказ код не отменяет;
- решения базы пишет второй сервер пары — `failed{reserve_away, peer}`, код жив.

Цена ошибки: двойная доставка события предъявляет код дважды (второй раз — «такого кода нет»
человеку, которому только что открыли доступ); наборы, сведённые до коммита или не сведённые, —
РФ-доступ не у того профиля; сбой сведения отнимает принятый код.
"""
from __future__ import annotations

import logging
import sqlite3

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.common import config
from awgbot.domain import adminid

pytestmark = pytest.mark.integration

OWNER, STRANGER, GUEST = 5310, 5311, 5312


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def _committed_holder(services, device: int) -> object:
    """Держатель устройства — глазами другого соединения: видно только закоммиченное."""
    con = sqlite3.connect(services.agent.kernel.path)
    try:
        return con.execute("SELECT holder_client_id FROM devices WHERE id = ?", (device,)).fetchone()[0]
    finally:
        con.close()


@pytest.fixture()
def syncs(services, monkeypatch):
    """Сведения наборов доступа через шлюзы: сколько раз и закоммичен ли к тому моменту держатель."""
    seen: list[object] = []
    watch: dict[str, int] = {}

    def spy() -> None:
        seen.append(_committed_holder(services, watch["device"]) if "device" in watch else None)
    monkeypatch.setattr(services, "reconcile_routing", spy)
    return seen, watch


async def test_a_claim_is_open_to_the_bot_journaled_and_not_repeated_under_the_same_key(services):
    assert "identity.claim" in serve.BOT_ACTS and "identity.claim" not in serve.ACTS
    created = services.create_client("Вера", 3, "year", 0)
    agent = _client(services)
    first = await _as(STRANGER, "u7.1", lambda: agent.identity.claim(created.invite_code))
    again = await _as(STRANGER, "u7.1", lambda: agent.identity.claim(created.invite_code))
    assert again == first and first.purpose == "profile" and first.target == created.client_id
    assert services.db.get_client_by_tg(STRANGER).id == created.client_id
    assert _journal(services) == [(f"telegram:{STRANGER}", "identity.claim", "ok")]


async def test_a_handover_code_names_the_new_holder_by_the_label(services, make_active_client):
    owner = make_active_client(name="Вася", tg_id=OWNER)
    dev = services.add_device(owner.id, "Телефон").device_id
    code = services.make_device_friendly(dev)
    agent = _client(services)
    await _as(STRANGER, "u8.1", lambda: agent.identity.claim(code, "Артём"))
    holder = services.db.get_client(services.db.get_device(dev).holder_client_id)
    assert holder.is_guest and holder.name == "Артём" and holder.tg_id == STRANGER


async def test_a_routed_device_handed_over_is_synced_once_after_the_commit(services, make_active_client, syncs):
    seen, watch = syncs
    owner = make_active_client(name="Вася", tg_id=OWNER)
    services.set_routing_allowed(owner.id, True)
    dev = services.add_device(owner.id, "Телефон").device_id
    assert services.db.get_device(dev).routing_on
    code = services.make_device_friendly(dev)
    seen.clear()
    watch["device"] = dev
    await _as(STRANGER, "u9.1", lambda: _client(services).identity.claim(code, "Артём"))
    holder = services.db.get_device(dev).holder_client_id
    assert holder is not None and seen == [holder], "наборы сведены не один раз или до коммита"


async def test_a_plain_device_handed_over_syncs_nothing(services, make_active_client, syncs):
    seen, _watch = syncs
    owner = make_active_client(name="Вася", tg_id=OWNER)
    dev = services.add_device(owner.id, "Телефон").device_id
    code = services.make_device_friendly(dev)
    seen.clear()
    await _as(STRANGER, "u10.1", lambda: _client(services).identity.claim(code, "Артём"))
    assert services.db.get_device(dev).holder_client_id is not None and seen == []


async def test_a_holder_becoming_an_owner_moves_the_devices_and_syncs_once_after_the_commit(
        services, make_active_client, monkeypatch):
    owner = make_active_client(name="Вася", tg_id=OWNER, device_limit=3)
    dev = services.add_device(owner.id, "Телефон").device_id
    assert services.activate_friend(services.make_device_friendly(dev), tg_id=GUEST, tg_name="Артём").ok
    created = services.create_client("Артём", 2, "year", 0)
    con_seen: list[object] = []

    def spy() -> None:
        con = sqlite3.connect(services.agent.kernel.path)
        try:
            con_seen.append(con.execute("SELECT client_id FROM devices WHERE id = ?", (dev,)).fetchone()[0])
        finally:
            con.close()
    monkeypatch.setattr(services, "reconcile_routing", spy)
    await _as(GUEST, "u11.1", lambda: _client(services).identity.claim(created.invite_code))
    assert services.db.get_device(dev).client_id == created.client_id
    assert con_seen == [created.client_id], "наборы сведены не один раз или до коммита"


async def test_a_failed_sync_does_not_take_the_claim_back(services, make_active_client, monkeypatch, caplog):
    owner = make_active_client(name="Вася", tg_id=OWNER)
    services.set_routing_allowed(owner.id, True)
    dev = services.add_device(owner.id, "Телефон").device_id
    code = services.make_device_friendly(dev)

    def broken() -> None:
        raise RuntimeError("DUMMY routing down")
    monkeypatch.setattr(services, "reconcile_routing", broken)
    with caplog.at_level(logging.WARNING, logger="awgbot.agent"):
        got = await _as(STRANGER, "u12.1", lambda: _client(services).identity.claim(code, "Артём"))
    assert got.target == dev and services.db.get_device(dev).holder_client_id is not None
    assert services.db.get_device_by_friend_code(code) is None, "код не погашен"
    assert any("DUMMY routing down" in r.getMessage() for r in caplog.records)


@pytest.fixture()
def no_admin(services, monkeypatch, tmp_path):
    """Установка без администратора с файлом окружения во временном каталоге."""
    monkeypatch.delitem(vars(config), "ADMIN_ID", raising=False)
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", 0)
    monkeypatch.setattr(config, "_admin_source", None)
    env = tmp_path / "env"
    env.write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", env)
    _ = services.agent
    config.admin_source_set(adminid.source(services))
    yield env
    adminid.stop()
    monkeypatch.setenv("ADMIN_ID", "1")


async def test_an_admin_code_has_the_environment_follow_after_the_commit(services, no_admin, monkeypatch):
    env = no_admin
    real = adminid.mirror
    seen: list[int] = []

    def spy(svc) -> bool:
        seen.append(adminid.primary(svc))                  # к этому моменту привязка уже записана
        return real(svc)
    monkeypatch.setattr(adminid, "mirror", spy)
    code = services.agent.identity.admin_code("first").code
    await _as(STRANGER, "u13.1", lambda: _client(services).identity.claim(code))
    assert seen == [STRANGER] and f"ADMIN_ID={STRANGER}" in env.read_text()


async def test_a_failed_environment_mirror_does_not_take_the_admin_code_back(services, no_admin, monkeypatch):
    def broken(svc) -> bool:
        raise OSError("DUMMY read-only")
    monkeypatch.setattr(adminid, "mirror", broken)
    code = services.agent.identity.admin_code("first").code
    got = await _as(STRANGER, "u14.1", lambda: _client(services).identity.claim(code))
    assert got.purpose == "admin" and services.admin_accounts() == {STRANGER}


async def test_a_claim_while_the_base_follows_is_refused_by_code_and_the_code_lives(services, no_admin):
    first = services.agent.identity.admin_code("first").code
    await _as(OWNER, "u15.1", lambda: _client(services).identity.claim(first))
    code = services.agent.identity.admin_code("add").code
    services.db.jrn_pass(holder="peer", role="follower", why="DUMMY")
    with pytest.raises(ApiError) as e:
        await _as(STRANGER, "u16.1", lambda: _client(services).identity.claim(code))
    assert (e.value.name, e.value.data.get("why"), e.value.data.get("peer")) == \
        ("failed", "reserve_away", services.reserve_peer_name())
    services.db.jrn_pass(holder="self", role="holder", why="DUMMY")
    await _as(STRANGER, "u17.1", lambda: _client(services).identity.claim(code))
    assert services.admin_accounts() == {OWNER, STRANGER}, "код не пережил отказ следования"
