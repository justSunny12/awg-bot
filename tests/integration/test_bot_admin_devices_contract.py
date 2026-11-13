"""Операции устройств администратора с провода класса `bot` (настоящий агент в процессе).

- новое устройство (`devices.add`) открыто боту: исполняется, в журнале действий — `telegram:<номер>`
  нажавшего и цель `profile:<номер>`; повтор под тем же ключом второго устройства не заводит;
- новое устройство администратора получает доводку тела (SSH к хосту и записи резолвера) ровно
  один раз — и когда его заводит прежний слой, и с провода; устройство пользователя — нет;
- предел устройства выше предела профиля-владельца отказывает `failed{over_profile, limit}` любому
  актору — и администратору, и владельцу; предел не записан, в журнале — отказ; ровно предел
  профиля и «без предела» — можно; словами бота отказ — прежние слова экранов предела;
- пользователь чужому профилю устройство не заводит (`denied{owner}`).

Цена ошибки: доводка вне тела — устройство администратора из чата ждёт SSH к хосту до такта;
правило только в боте — терминал или ключ API ставят устройству больше, чем даёт профиль.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot import errors, texts
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.common import config

pytestmark = pytest.mark.integration

OWNER, OTHER = 5160, 5161
GB = 1 << 30


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


@pytest.fixture()
def world(services, make_active_client, monkeypatch):
    """Администратор (как после старта службы), владелец с пределом профиля 10 ГБ, посторонний;
    вызовы доводки устройства администратора — в `follow`."""
    services.ensure_admin_client()
    owner = make_active_client(name="Вера", tg_id=OWNER, traffic_limit=10 * GB)
    make_active_client(name="Олег", tg_id=OTHER)
    follow: list[str] = []
    monkeypatch.setattr(services, "_admin_device_added", lambda: follow.append("admin"))
    return services, owner, follow


async def test_add_is_open_to_the_bot_journaled_and_not_repeated_under_the_key(world):
    services, owner, follow = world
    agent = _client(services)
    assert "devices.add" in serve.BOT_ACTS
    first = await _as(OWNER, "1:30:a", lambda: agent.devices.add(owner.id, "Телефон"))
    again = await _as(OWNER, "1:30:a", lambda: agent.devices.add(owner.id, "Телефон"))
    assert again == first
    assert [d.name for d in services.db.list_devices(owner.id)] == ["Телефон"]
    assert _journal(services) == [(f"telegram:{OWNER}", "devices.add", f"profile:{owner.id}", "ok")]
    assert follow == [], "доводка устройства администратора на устройстве пользователя"


async def test_an_admin_device_gets_the_follow_up_once_from_the_wire_and_from_the_old_layer(world):
    services, _owner, follow = world
    agent = _client(services)
    admin = services.admin_client()
    await _as(config.ADMIN_ID, "1:31:a", lambda: agent.devices.add(admin.id, "iPad"))
    assert follow == ["admin"]
    services.add_device(admin.id, "Mac")
    assert follow == ["admin", "admin"], "прежний слой: доводка не один раз на устройство"


async def test_a_user_adds_no_device_to_a_foreign_profile(world):
    services, owner, _follow = world
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(OTHER, "1:32:a", lambda: agent.devices.add(owner.id, "x"))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "owner")


@pytest.mark.parametrize("uid", [OWNER, "admin"])
async def test_a_device_limit_above_the_profile_is_refused_for_any_actor(world, uid):
    services, owner, _follow = world
    actor = config.ADMIN_ID if uid == "admin" else uid
    phone = services.add_device(owner.id, "Телефон").device_id
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(actor, "1:40:a", lambda: agent.traffic.limit_device_put(phone, 10 * GB + 1))
    assert (e.value.name, e.value.data.get("why"), e.value.data.get("limit")) == ("failed", "over_profile", 10 * GB)
    assert errors.error_text(e.value) == texts.device_limit_over(10 * GB)
    assert services.db.get_device(phone).traffic_limit == 0
    await _as(actor, "1:41:a", lambda: agent.traffic.limit_device_put(phone, 10 * GB))
    assert services.db.get_device(phone).traffic_limit == 10 * GB
    await _as(actor, "1:42:a", lambda: agent.traffic.limit_device_put(phone, 0))
    assert services.db.get_device(phone).traffic_limit == 0
    outcomes = [(op, outcome) for _a, op, _t, outcome in _journal(services) if op == "traffic.limit_device_put"]
    assert outcomes == [("traffic.limit_device_put", "failed"), ("traffic.limit_device_put", "ok"),
                        ("traffic.limit_device_put", "ok")]
