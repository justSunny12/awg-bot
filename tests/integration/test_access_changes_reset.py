"""Роль сменилась у агента — следующее событие человека видит новую роль, не дожидаясь срока памяти бота.

Память «кто это» — у бота (awgbot/bot/agent/who.py), сбрасывает её агент: каждое место, после которого
ответ «кто я» мог устареть, говорит точке модуля прав (awgbot/agent/access/api.py, `changes()`), а
сборка охраны входа подписывает на неё память бота. Здесь — каждое такое место: коммит базы (привязка
профиля, удаление, блокировка, второй аккаунт администратора, действие с терминала), коммит хранилища
бота, применение и перенос журнала пары (коммит мимо транзакций базы), администратор второго сервера
(слово `st` прежней и новой формы, удаление пары), принятый код администратора, остановка службы.

Цена ошибки: роль сменилась, а память не сброшена — посторонний с минуту видит меню чужого профиля,
бывший администратор сохраняет доступ, новый администратор второго сервера остаётся посторонним.
"""
from __future__ import annotations

import pytest
from aiogram.types import Chat, Message, User

from awgbot.agent import serve
from awgbot.agent.access import api as access_api
from awgbot.agent.blocks.masks import ClientBlock
from awgbot.agent.identity.model import BindingRef
from awgbot.bot.agent import AgentClient, scope, who
from awgbot.common import config
from awgbot.domain import accessmemo, adminid
from awgbot.util import pairproto
from tests import botagent
from tests.botagent import access_of, forget_access
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv
followed_cache = botagent.followed_cache

USER, SECOND, NEW_PEER = 6150, 6243, 6301


@pytest.fixture(autouse=True)
def _fresh():
    forget_access()
    yield
    forget_access()


class Told:
    """Точка вместо настоящей — у одного места: что оно сказало (подменой имени договора в его модуле)."""

    def __init__(self) -> None:
        self.calls: list = []

    def changes(self) -> "Told":
        return self

    def changed(self, actor=None) -> None:
        self.calls.append(actor)


async def _seen(mw, uid: int, text: str = "привет") -> dict | None:
    """Данные хендлера от охраны входа (None — молчание)."""
    seen: dict = {}

    async def handler(event, data):
        seen.update(data)
        return "HANDLED"
    user = User.model_construct(id=uid, is_bot=False, first_name="U", username="")
    msg = Message.model_construct(message_id=1, text=text, chat=Chat.model_construct(id=uid, type="private"))
    out = await mw(handler, msg, {"event_from_user": user})
    return seen if out == "HANDLED" else None


async def _role(mw, uid: int, text: str = "привет") -> str | None:
    seen = await _seen(mw, uid, text)
    return None if seen is None else seen["role"]


def _tg(uid: int) -> BindingRef:
    return BindingRef(provider="telegram", subject=str(uid), label="", handle="")


# ── запись в базу: роль пользователя ─────────────────────────────────────────

async def test_a_profile_bound_by_an_invite_is_a_user_on_the_next_event(services):
    mw = access_of(services)
    created = services.create_client("Вера", 3, "month")
    assert await _role(mw, USER) is None                   # посторонний — и запомнен посторонним
    assert services.activate_client(created.invite_code, USER).ok
    assert await _role(mw, USER) == "client", "привязанный профиль ждал срока памяти охраны входа"


async def test_a_removed_profile_is_a_stranger_on_the_next_event(services, make_active_client):
    mw = access_of(services)
    c = make_active_client(name="Вера", tg_id=USER)
    assert await _role(mw, USER) == "client"
    services.delete_client_with_devices(c.id)
    assert await _role(mw, USER) is None, "удалённый профиль видел меню до срока памяти охраны входа"


async def test_a_block_is_seen_by_the_next_event(services, make_active_client):
    mw = access_of(services)
    c = make_active_client(name="Вера", tg_id=USER)
    before = await _seen(mw, USER)
    assert int(before["client"].block_reason) == 0
    services.block_client_manual(c.id, ClientBlock.ADMIN_NOTIFIED, False)
    after = await _seen(mw, USER)
    assert int(after["client"].block_reason) & int(ClientBlock.ADMIN_NOTIFIED), \
        "заблокированный получил прежний профиль из памяти охраны входа"


# ── запись в базу: администратор ─────────────────────────────────────────────

async def test_a_second_admin_account_gets_and_loses_the_role_on_the_next_event(services):
    mw = access_of(services)
    main = int(config.ADMIN_ID)
    assert await _role(mw, SECOND) is None
    services.agent.identity.admin_put([_tg(main), _tg(SECOND)])
    assert await _role(mw, SECOND) == "admin", "второй аккаунт администратора ждал срока памяти"
    services.agent.identity.admin_put([_tg(main)])
    assert await _role(mw, SECOND) is None, "снятый аккаунт администратора сохранил доступ до срока памяти"


async def test_a_profile_removed_by_the_admin_through_the_agent_is_a_stranger_on_the_next_event(
        services, make_active_client):
    """Действие другого актора: администратор удалил профиль операцией агента — человек, чей это был
    профиль, на следующем событии посторонний."""
    main = int(config.ADMIN_ID)
    services.agent.identity.admin_put([_tg(main)])
    mw = access_of(services)
    c = make_active_client(name="Вера", tg_id=USER)
    assert await _role(mw, USER) == "client"
    agent = AgentClient.connect(serve.inproc(services.agent))
    with scope(f"telegram:{main}", "k-remove"):
        await agent.users.remove(c.id)
    assert await _role(mw, USER) is None, "удалённый администратором профиль видел меню до срока памяти"


def test_an_action_from_the_terminal_resets_the_bot_cache(services, followed_cache):
    """Действие не из бота: код администратора выпущен с терминала — запись агента, о которой бот
    узнаёт той же точкой."""
    from awgbot.proto.dispatch import Session
    from awgbot.proto.frame import Meta, Request
    services.agent.identity.admin_put([_tg(int(config.ADMIN_ID)),
                                       BindingRef(provider="cli", subject="root", label="", handle="")])
    cache = followed_cache
    cache.put(USER, "stranger", None)
    s = Session("cli")
    s.part, s.greeted = "cli", True
    got = serve.dispatcher(services.agent).handle(
        s, Request("identity.admin_code", {"mode": "add"}, Meta("cli:root", idem="k-code"), 1))[0]
    assert got.error is None, got.error
    assert cache.get(USER) is None, "запись с терминала оставила прежнюю роль в памяти бота"


# ── коммит мимо транзакций базы: журнал пары ─────────────────────────────────

@pytest.mark.jrn_raw("подменённый применитель коммитит мимо захвата")
def test_applying_the_journal_of_the_holder_resets_the_cache(db, monkeypatch, followed_cache):
    """События держателя ложатся сырым коммитом — подписчики коммита базы его не видят: память
    сбрасывает само хранилище журнала."""
    from awgbot.agent.reserve.journal.store import apply as _apply
    cache = followed_cache
    monkeypatch.setattr(_apply, "apply", lambda conn, events, **kw: conn.commit())
    cache.put(USER, "client", None)
    db.jrn_apply([])
    assert cache.get(USER) is None, "применённые события держателя оставили прежнюю роль в памяти бота"


@pytest.mark.jrn_raw("подменённый перенос коммитит мимо захвата")
def test_rebasing_the_tail_of_the_other_side_resets_the_cache(db, monkeypatch, followed_cache):
    from awgbot.agent.reserve.journal.store import rebase as _rebase
    cache = followed_cache
    monkeypatch.setattr(_rebase, "rebase", lambda conn, events, **kw: conn.commit())
    cache.put(USER, "client", None)
    db.jrn_rebase([])
    assert cache.get(USER) is None, "перенесённый хвост оставил прежнюю роль в памяти бота"


# ── администратор второго сервера ────────────────────────────────────────────

def _st_in(services, **over) -> None:
    services.reserve_st_in(pairproto.check(pairproto.PAIR_PROTO, "st", rm.peer_st(**over), pairproto.INVITER))


async def test_a_new_peer_admin_named_by_a_descriptor_moves_the_role_on_the_next_event(services, rsv):
    rc.pair_as_inviter(services, rsv)
    rc.own_admin(services)
    mw = access_of(services)
    assert await _role(mw, PEER_ADMIN) == "peer_admin" and await _role(mw, NEW_PEER) is None
    _st_in(services, admin=rc.desc(NEW_PEER))
    assert await _role(mw, NEW_PEER) == "peer_admin", "новый администратор второго сервера ждал срока памяти"
    assert await _role(mw, PEER_ADMIN) is None, "прежний администратор второго сервера сохранил роль"


async def test_a_new_peer_admin_named_by_a_number_moves_the_role_on_the_next_event(services, rsv):
    rc.pair_as_inviter(services, rsv)
    mw = access_of(services)
    assert await _role(mw, PEER_ADMIN) == "peer_admin" and await _role(mw, NEW_PEER) is None
    st = services.reserve_st_body()
    services.reserve_st_in({**st, "name": "Beta", "self": rc.HOST_B, "admin_id": NEW_PEER})
    assert await _role(mw, NEW_PEER) == "peer_admin"
    assert await _role(mw, PEER_ADMIN) is None


async def test_unpairing_takes_the_peer_admin_role_away_on_the_next_event(services, rsv):
    rc.pair_as_inviter(services, rsv)
    mw = access_of(services)
    assert await _role(mw, PEER_ADMIN) == "peer_admin"
    services.reserve_unpair()
    assert await _role(mw, PEER_ADMIN) is None


@pytest.mark.parametrize("module, act", [
    ("awgbot.agent.reserve.pair.peeradmin", lambda s: _st_in(s, admin=rc.desc(NEW_PEER))),
    ("awgbot.agent.reserve.session.session", lambda s: s.reserve_st_in(rm.peer_st(admin_id=NEW_PEER))),
    ("awgbot.agent.reserve.pair.unpair", lambda s: s.reserve_unpair()),
], ids=["descriptor", "number", "unpair"])
def test_each_body_of_the_reserve_tells_the_point_itself(services, rsv, monkeypatch, module, act):
    """Тело говорит точке само, не полагаясь на коммит рядом: после переноса на автоматы запись и
    слово о ней могут разойтись по транзакциям."""
    import importlib
    rc.pair_as_inviter(services, rsv)
    told = Told()
    monkeypatch.setattr(importlib.import_module(module), "access_api", told)
    act(services)
    assert told.calls == [None], f"{module}: точке «состав доступа изменился» сказано {told.calls}"


# ── код администратора и остановка службы ────────────────────────────────────

@pytest.fixture()
def unclaimed(services, monkeypatch, tmp_path):
    """Установка без администратора: номер администратора — у идентичности через поставщика."""
    monkeypatch.delitem(vars(config), "ADMIN_ID", raising=False)
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", 0)
    monkeypatch.setattr(config, "_admin_source", None)
    env = tmp_path / "env"
    env.write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", env)
    forget_access()
    _ = services.agent
    config.admin_source_set(adminid.source(services))
    yield services
    adminid.stop()
    monkeypatch.setenv("ADMIN_ID", "1")


async def test_an_accepted_admin_code_makes_the_account_an_admin_on_the_next_event(unclaimed):
    services = unclaimed
    mw = access_of(services)
    first = services.admin_code_claim(USER, services.agent.identity.admin_code("first").code)
    assert first["ok"], first
    assert await _role(mw, SECOND) is None
    got = services.admin_code_claim(SECOND, services.agent.identity.admin_code("add").code)
    assert got["ok"], got
    assert await _role(mw, SECOND) == "admin", "аккаунт, принявший код администратора, ждал срока памяти"
    assert services.admin_accounts() == {USER, SECOND}, "перечень аккаунтов администратора остался прежним"


def test_the_accepted_admin_code_tells_the_point_itself(unclaimed, monkeypatch):
    from awgbot.domain.services import adminaccess
    services = unclaimed
    code = services.agent.identity.admin_code("first").code
    told = Told()
    monkeypatch.setattr(adminaccess, "access_api", told)
    assert services.admin_code_claim(USER, code)["ok"]
    assert told.calls == [None]


def test_stopping_the_service_forgets_the_admin_number_and_the_bot_cache(unclaimed, followed_cache):
    """Остановка службы записи в базу не делает: и своя память номера администратора, и память бота
    сбрасываются словом точке."""
    services = unclaimed
    assert services.admin_code_claim(USER, services.agent.identity.admin_code("first").code)["ok"]
    assert config.ADMIN_ID == USER and adminid._primary.get() == USER
    cache = followed_cache
    cache.put(SECOND, "stranger", None)
    adminid._primary.put(USER)
    adminid.stop()
    assert adminid._primary.get() is accessmemo.MISS, "номер администратора пережил остановку службы"
    assert cache.get(SECOND) is None


# ── короткая память прежнего слоя ────────────────────────────────────────────

def test_the_legacy_memo_keeps_fifteen_seconds_and_drops_on_any_change(monkeypatch):
    t = [100.0]
    monkeypatch.setattr(accessmemo.time, "monotonic", lambda: t[0])
    memo = accessmemo.Memo()
    try:
        assert accessmemo.TTL_SECONDS == who.TTL_SECONDS == 15.0
        assert memo.get() is accessmemo.MISS
        memo.put(0)                                        # и пустой ответ — ответ: без него запрос на каждый шаг
        t[0] += 15.0
        assert memo.get() == 0
        t[0] += 0.001
        assert memo.get() is accessmemo.MISS
        memo.put(frozenset({1}))
        access_api.changes().changed("telegram:1")
        assert memo.get() is accessmemo.MISS, "смена доступа одного аккаунта не сбросила память об администраторе"
    finally:
        access_api.changes().unsubscribe(memo._changed)


def test_the_admin_accounts_follow_a_write_without_waiting(services):
    main = int(config.ADMIN_ID)
    services.agent.identity.admin_put([_tg(main)])
    assert services.admin_accounts() == {main}
    services.agent.identity.admin_put([_tg(main), _tg(SECOND)])
    assert services.admin_accounts() == {main, SECOND}
