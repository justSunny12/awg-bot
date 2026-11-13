"""Охрана входа бота над настоящим агентом: чтения входа, запись имени аккаунта, сброс кэша, вид профиля.

- Ограждение и пульт (`reserve.fenced`, `reserve.pult`) бот спрашивает о каждом, кто пишет, — и о
  постороннем; через терминал они закрыты.
- Имя аккаунта (`identity.label_put`) бот пишет от имени самого человека: администратору,
  пользователю и держателю — да, постороннему — нет; терминалу действие не открыто.
- Запись идентичности (любой коммит агента) сбрасывает кэш входа: следующее событие снова
  спрашивает «кто я».
- Вид своего профиля отдаёт те же значения под теми же именами, что профиль прежнего вида, — и на
  состояниях с приостановкой, отсрочкой и пределом трафика.

Цена ошибки: посторонний пишет имена чужим привязкам; ограждённый сервер не может сказать
постороннему, что решений сейчас нет; после записи роль держится до конца срока кэша; текст,
переведённый на вид, печатает другие байты.
"""
from __future__ import annotations

import dataclasses

import pytest
from aiogram.types import Chat, Message, User

from awgbot.agent import access_cache, serve
from awgbot.bot.agent import AgentClient, scope
from awgbot.bot.screens.profile import ProfileView, view
from awgbot.proto.errors import ApiError
from tests.botagent import access_of

pytestmark = pytest.mark.integration

USER = 6100
STRANGER = 6199


@pytest.fixture(autouse=True)
def _fresh_cache():
    access_cache.invalidate_all()
    yield
    access_cache.invalidate_all()


def _bot(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(services, actor: str, call):
    agent = _bot(services)
    with scope(actor, None):
        return await call(agent)


async def _say(services, mw, uid: int, name: str = "U"):
    seen: dict = {}

    async def handler(event, data):
        seen.update(data)
        return "HANDLED"
    user = User.model_construct(id=uid, is_bot=False, first_name=name, username=None)
    msg = Message.model_construct(message_id=1, text="привет", chat=Chat.model_construct(id=uid, type="private"))
    out = await mw(handler, msg, {"event_from_user": user})
    return seen if out == "HANDLED" else None


# ── чтения входа ─────────────────────────────────────────────────────────────

async def test_the_fence_and_the_pult_are_read_for_a_stranger_too(services, monkeypatch):
    actor = f"telegram:{STRANGER}"
    assert await _as(services, actor, lambda a: a.reserve.fenced()) is False
    assert await _as(services, actor, lambda a: a.reserve.pult()) is False
    services.__dict__["_quo_fenced"] = True
    monkeypatch.setattr(services, "reserve_pult_on", lambda: True)
    assert await _as(services, actor, lambda a: a.reserve.fenced()) is True
    assert await _as(services, actor, lambda a: a.reserve.pult()) is True


@pytest.mark.parametrize("op", ["fenced", "pult"])
def test_the_fence_and_the_pult_are_closed_to_the_terminal(services, op):
    from awgbot.proto.dispatch import Session
    from awgbot.proto.frame import Meta, Request
    s = Session("cli")
    s.part, s.greeted = "cli", True
    got = serve.dispatcher(services.agent).handle(s, Request(f"reserve.{op}", {}, Meta("cli:root"), 1))[0]
    assert got.error is not None and (got.error.name, got.error.data.get("why")) == ("denied", "via")


def test_without_the_bodies_the_fence_and_the_pult_say_no():
    from awgbot.agent.kernel.clock import Clock
    from awgbot.agent.reserve.ops import Reserve
    r = Reserve(object(), clock=Clock())
    assert r.fenced() is False and r.pult() is False


# ── имя аккаунта ─────────────────────────────────────────────────────────────

async def test_the_person_with_a_profile_writes_his_account_name(services, make_active_client):
    make_active_client(tg_id=USER)
    got = await _as(services, f"telegram:{USER}",
                    lambda a: a.identity.label_put("telegram", str(USER), "DUMMY-name", "dummy_handle"))
    assert got is True
    fresh = services.db.get_client_by_tg(USER)
    assert (fresh.tg_name, fresh.tg_username) == ("DUMMY-name", "dummy_handle")


async def test_a_stranger_writes_no_account_name(services, make_active_client):
    make_active_client(tg_id=USER)
    with pytest.raises(ApiError) as e:
        await _as(services, f"telegram:{STRANGER}", lambda a: a.identity.label_put("telegram", str(USER), "X", ""))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")


def test_the_account_name_is_an_action_of_the_bot_only():
    assert "identity.label_put" in serve.BOT_ACTS
    assert "identity.label_put" not in serve.ACTS and "identity.label_put" not in serve.GW_ACTS


async def test_the_middleware_writes_the_name_into_the_action_log_of_the_person(services, make_active_client):
    make_active_client(tg_id=USER)
    await _say(services, access_of(services), USER, name="DUMMY-new")
    with services.agent.kernel.tx() as cur:
        rows = [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log "
                                              "WHERE op = 'identity.label_put'")]
    assert rows == [(f"telegram:{USER}", "identity.label_put", "ok")]


# ── сброс кэша ───────────────────────────────────────────────────────────────

async def test_an_identity_write_drops_the_cache_of_the_entry(services, make_active_client, monkeypatch):
    make_active_client(tg_id=USER)
    calls = []
    orig = services.agent.access.whoami
    monkeypatch.setattr(services.agent.access, "whoami", lambda: (calls.append(1), orig())[1])
    mw = access_of(services)
    await _say(services, mw, USER)
    await _say(services, mw, USER)
    assert len(calls) == 1
    services.agent.identity.label_put("telegram", str(USER), "U", "")     # запись идентичности — коммит агента
    await _say(services, mw, USER)
    assert len(calls) == 2, "после записи идентичности роль взята из кэша"


# ── вид профиля ──────────────────────────────────────────────────────────────

_FIELDS = [f.name for f in dataclasses.fields(ProfileView)] + ["is_guest", "is_paused", "effective_period_end"]


def _view(services, pid: int) -> ProfileView:
    a = services.agent
    return view(a.users.get(pid), a.subscription.get(pid), a.traffic.month(pid))


def _same(services, pid: int) -> list[str]:
    pv, client = _view(services, pid), services.db.get_client(pid)
    return [f"{name}: {getattr(pv, name)!r} != {getattr(client, name)!r}" for name in _FIELDS
            if getattr(pv, name) != getattr(client, name)]


@pytest.mark.parametrize("state", ["fresh", "month", "user_pause", "admin_open", "admin_fixed", "resumed", "grace",
                                   "traffic_limit"])
def test_the_view_says_what_the_old_profile_says(services, make_active_client, state):
    kind = "month" if state == "month" else "year"
    c = make_active_client(tg_id=USER, period_kind=kind)
    if state == "user_pause":
        assert services.enter_pause(c.id, 7)[0]
    elif state == "admin_open":
        services.enter_admin_pause(c.id, 0)
    elif state == "admin_fixed":
        services.enter_admin_pause(c.id, 5)
    elif state == "resumed":
        assert services.enter_pause(c.id, 7)[0]
        assert services.exit_pause(c.id, auto=False)[0]
    elif state == "grace":
        assert services.activate_grace(c.id, 14)[0]
    elif state == "traffic_limit":
        services.set_client_traffic_limit(c.id, 5 << 30)
    assert _same(services, c.id) == []


async def test_the_middleware_hands_the_view_of_the_own_profile(services, make_active_client):
    c = make_active_client(tg_id=USER)
    services.enter_admin_pause(c.id, 0)
    access_cache.invalidate_all()
    seen = await _say(services, access_of(services), USER)
    assert seen["role"] == "client" and seen["profile"] is not None
    assert [n for n in _FIELDS if getattr(seen["profile"], n) != getattr(seen["client"], n)] == []
