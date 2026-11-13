"""Действия профилей у администратора с провода класса `bot` над настоящим агентом в процессе, создание
профиля одной операцией и слово держателям при удалении профиля.

- открытые боту действия профилей (создание, имя, места, удаление, срок, приостановка, предел трафика,
  ручные блокировки) исполняются, в журнале действий — `telegram:<номер>` администратора и цель;
  повтор под тем же ключом второй раз не исполняется; пользователю — `denied{role}`;
- `users.create` задаёт срок и предел той же транзакцией: профиль — с видом периода и пределом; вида нет
  в настройках — `failed{kind}` с именем вида, профиля нет;
- `users.remove` говорит держателю каждого снятого устройства событием «удалено при удалении профиля» —
  и тогда, когда пир другого устройства не снялся и профиль остался;
- карточка и список профилей через диспетчер над агентом собираются над агентом, и карточка над агентом —
  те же байты, что прежняя сборка, в разных состояниях профиля.

Цена ошибки: действие из чата мимо журнала — кто удалил профиль, не найти; двойное касание — два профиля
вместо одного; профиль без срока, о котором просили; держатель, у которого VPN погас без объяснений.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.devices.ops import Refused
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.admin.clients import cards, client_card_parts
from awgbot.bot.screens import profcard
from awgbot.common import config
from awgbot.proto import events as ev
from tests import eventkit, eventto
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

USER, HOLDER = 5270, 5271
GB = 1 << 30
OPENED = ("users.create", "users.name_put", "users.limit_put", "users.remove", "subscription.extend",
          "subscription.dates_put", "subscription.resume", "traffic.limit_profile_put", "blocks.profile_block",
          "blocks.profile_unblock", "blocks.device_block", "blocks.device_unblock")


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


@pytest.fixture()
def agent(services) -> AgentClient:
    services.ensure_admin_client()
    return AgentClient.connect(serve.inproc(services.agent))


def _count(services) -> int:
    with services.agent.kernel.tx() as cur:
        return int(cur.execute("SELECT COUNT(*) FROM clients").fetchone()[0])


def test_the_profile_actions_are_open_to_the_bot():
    assert set(OPENED) <= serve.BOT_ACTS


async def test_the_actions_are_journaled_from_the_admin_with_their_target(services, agent, make_active_client):
    c = make_active_client(name="Вера", tg_id=USER)
    dev = services.add_device(c.id, "Ноут").device_id
    admin = config.ADMIN_ID
    steps = [
        ("users.name_put", lambda: agent.users.name_put(c.id, "Вера2"), f"profile:{c.id}"),
        ("users.limit_put", lambda: agent.users.limit_put(c.id, 5, notify=False), f"profile:{c.id}"),
        ("traffic.limit_profile_put", lambda: agent.traffic.limit_profile_put(c.id, 10 * GB), f"profile:{c.id}"),
        ("subscription.extend", lambda: agent.subscription.extend(c.id, "month", True, owner=False), f"profile:{c.id}"),
        ("subscription.dates_put", lambda: agent.subscription.dates_put(
            c.id, "2026-01-01T00:00:00+03:00", None, owner=False, changed=True), f"profile:{c.id}"),
        ("blocks.device_block", lambda: agent.blocks.device_block(dev, "admin_silent", notify=False), f"device:{dev}"),
        ("blocks.device_unblock", lambda: agent.blocks.device_unblock(dev, "admin_silent", notify=False),
         f"device:{dev}"),
        ("blocks.profile_block", lambda: agent.blocks.profile_block(c.id, "admin_silent", notify=False, pause=0),
         f"profile:{c.id}"),
        ("subscription.resume", lambda: agent.subscription.resume(c.id, "admin"), f"profile:{c.id}"),
        ("blocks.profile_unblock", lambda: agent.blocks.profile_unblock(c.id, "admin_silent", notify=False),
         f"profile:{c.id}"),
        ("users.remove", lambda: agent.users.remove(c.id), f"profile:{c.id}"),
    ]
    for i, (_op, step, _target) in enumerate(steps):
        await _as(admin, f"1:{30 + i}:a", step)
    assert _journal(services) == [(f"telegram:{admin}", op, target, "ok") for op, _s, target in steps]
    assert services.db.get_client(c.id) is None


async def test_creation_sets_the_period_and_the_limit_in_one_transaction(services, agent):
    created = await _as(config.ADMIN_ID, "1:40:a", lambda: agent.users.create("Ксюша", 2, "month", 70 * GB))
    again = await _as(config.ADMIN_ID, "1:40:a", lambda: agent.users.create("Ксюша", 2, "month", 70 * GB))
    assert again == created, "повтор под ключом исполнен второй раз"
    c = services.db.get_client(created.profile.id)
    assert (c.name, c.device_limit, c.period_kind, int(c.traffic_limit), c.activation_status) == (
        "Ксюша", 2, "month", 70 * GB, "pending")
    assert c.period_end, "первый период не начат"
    assert [r[1] for r in _journal(services)] == ["users.create"]


async def test_a_period_kind_outside_the_settings_leaves_no_profile(services, agent):
    """Вида нет в договоре — клиент агента не пропускает вызов на провод вовсе (бот проверяет вид заранее)."""
    before = _count(services)
    with pytest.raises(ValueError):
        await _as(config.ADMIN_ID, "1:41:a", lambda: agent.users.create("Ф", 2, "decade"))
    assert _count(services) == before


async def test_a_refused_period_inside_creation_names_the_kind(services, monkeypatch):
    """Вид, который договор пропустил, а настройки установки не знают, — отказ модуля подписок внутри
    создания: профиля нет, отказ называет вид."""
    from awgbot.agent.subscription import _period
    real = _period.start
    monkeypatch.setattr(_period, "start", lambda s, profile, kind: real(s, profile, "decade"))
    before = _count(services)
    with pytest.raises(ApiError) as e:
        services.agent.users.create("Ф", 2, "week")
    assert (e.value.name, e.value.data) == ("failed", {"why": "kind", "kind": "week"})
    assert _count(services) == before


async def test_a_user_opens_none_of_the_profile_actions(services, agent, make_active_client):
    c = make_active_client(name="Вера", tg_id=USER)
    for step in (lambda: agent.users.create("X", 1, "month"), lambda: agent.users.name_put(c.id, "Y"),
                 lambda: agent.users.remove(c.id), lambda: agent.subscription.extend(c.id, "month", True),
                 lambda: agent.blocks.profile_block(c.id, "admin_silent")):
        with pytest.raises(ApiError) as e:
            await _as(USER, "1:50:x", step)
        assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert _journal(services) == []


# ── удаление профиля: слово держателям ──────────────────────────────────────

def _lent(services, make_active_client, owner_tg: int = USER, holder_tg: int = HOLDER):
    c = make_active_client(name="Даритель", tg_id=owner_tg)
    lent = services.add_device(c.id, "Планшет").device_id
    assert services.activate_friend(services.make_device_friendly(lent), tg_id=holder_tg, tg_name="Гость").ok
    return c, lent


def test_the_holder_of_a_removed_device_is_told_by_the_removal(services, make_active_client):
    c, lent = _lent(services, make_active_client)
    services.add_device(c.id, "Своё")
    got = eventto.fresh(services, lambda: services.agent.users.remove(c.id), ev.evt_device_removed)
    assert [(e.variant, e.role) for e in got] == [("profile_deleted", "holder")]
    assert got[0].fields["device"] == {"id": lent, "name": "Планшет"}
    assert eventto.accounts(services, got[0]) == [HOLDER]


def test_the_holder_is_told_even_when_another_peer_stays(services, make_active_client, monkeypatch):
    c, lent = _lent(services, make_active_client)
    stuck = services.add_device(c.id, "Ноут").device_id
    host = services.agent.devices._p.host
    real, key = host.peer_remove, services.db.get_device(stuck).public_key

    def remove(public_key, iface):
        if public_key == key:
            raise Refused("awg: пир не снят")
        return real(public_key, iface)
    monkeypatch.setattr(host, "peer_remove", remove)
    got = eventto.fresh(services, lambda: services.agent.users.remove(c.id), ev.evt_device_removed)
    assert services.db.get_client(c.id) is not None and services.db.get_device(lent) is None
    assert [(e.variant, eventto.accounts(services, e)) for e in got] == [("profile_deleted", [HOLDER])]


def test_a_removal_without_handed_devices_tells_nobody(services, make_active_client):
    c = make_active_client(name="Один", tg_id=USER)
    services.add_device(c.id, "Своё")
    assert eventto.fresh(services, lambda: services.agent.users.remove(c.id), ev.evt_device_removed) == []
    assert eventkit.queued(services, ev.evt_device_removed) == []


# ── карточка и список над агентом ────────────────────────────────────────────

async def test_the_card_and_the_list_are_built_over_the_agent(services, make_active_client, monkeypatch):
    services.ensure_admin_client()
    c = make_active_client(name="Ксюша", tg_id=USER)
    chat = Chat(dispatcher_of("client", services), config.ADMIN_ID)
    built: list = []
    real_card, real_list = profcard.card_data, profcard.list_screen

    async def card(agent, number):
        built.append(("card", int(number)))
        return await real_card(agent, number)

    async def listing(agent, chat_id):
        built.append(("list", 0))
        return await real_list(agent, chat_id)
    monkeypatch.setattr(profcard, "card_data", card)
    monkeypatch.setattr(profcard, "list_screen", listing)
    await chat.press(Menu(action="clients"))
    await chat.press(ClientCB(action="open", client_id=c.id))
    assert built == [("list", 0), ("card", c.id)], "экран собрал прежний слой"
    assert _journal(services) == []


def _states(services, make_active_client):
    """Профили в разных состояниях: устройства, РФ-доступ и трафик; ждёт приглашения; на паузе; под ручной
    блокировкой; с устройством, переданным другу."""
    from awgbot.agent.blocks import ClientBlock
    rich = make_active_client(name="Ксюша", tg_id=USER)
    phone = services.add_device(rich.id, "Телефон").device_id
    services.add_device(rich.id, "Ноут")
    services.set_routing_allowed_many([rich.id], True)
    services.db.add_traffic_bulk([(phone, 3 * GB, GB // 2)])
    pending = services.create_client("Петя", 2, "month").client_id
    paused = make_active_client(name="Боря", tg_id=5272)
    assert services.enter_pause(paused.id, 5)[0]
    blocked = make_active_client(name="Аня", tg_id=5273, traffic_limit=10 * GB)
    services.block_client_manual(blocked.id, ClientBlock.ADMIN_SILENT, False)
    giver, _lent_dev = _lent(services, make_active_client, 5274, 5275)
    return [rich.id, pending, paused.id, blocked.id, giver.id]


async def test_the_card_over_the_agent_is_the_card_of_the_prior_layer(services, agent, make_active_client):
    services.bot_username = "awg_test_bot"
    for number in _states(services, make_active_client):
        over = await _as(config.ADMIN_ID, None, lambda n=number: cards.card_parts(agent, n, "awg_test_bot"))
        prior = await client_card_parts(services, number)
        assert over is not None and prior is not None
        assert over[0] == prior[0], number
        assert over[1].model_dump() == prior[1].model_dump(), number


async def test_the_list_over_the_agent_is_the_list_of_the_prior_layer(services, agent, make_active_client):
    from awgbot.bot.handlers.admin.clients import clients_screen
    _states(services, make_active_client)
    over = await _as(config.ADMIN_ID, None, lambda: profcard.list_screen(agent, 0))
    prior = await clients_screen(services, 0)
    assert over[0] == prior[0] and over[1].model_dump() == prior[1].model_dump()
