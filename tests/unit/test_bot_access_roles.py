"""Охрана входа бота над подставным агентом: роль человека — из ответа агента «кто я».

Таблица ролей: администратор (и вторым аккаунтом, и аккаунтом из окружения установки без участника),
администратор второго сервера (и он же администратор этого), пользователь, держатель переданных
устройств, посторонний (команды активации и код администратора — к активации, прочее — молчание),
ограждение кворумом и пульт у основы. Кэш: второе событие в сроке — без обхода агента, сброс кэша —
снова «кто я». Имя аккаунта на привязке — действием агента без ключа события: номер действия
хендлера под ключом события от него не сдвигается.

Цена ошибки: администратор вторым аккаунтом получает экран пользователя (или молчание); посторонний
получает меню чужого профиля; ограждённый сервер пускает пользователя к решениям; двойное нажатие
после смены имени в Telegram исполняет действие дважды.
"""
from __future__ import annotations

import re

import pytest
from aiogram import F, Router
from aiogram.types import Chat, Message, User

from awgbot.agent.access.model import Who
from awgbot.agent.models import Client
from awgbot.bot.agent import who as whomod
from awgbot.bot.middleware import AccessMiddleware
from awgbot.bot.screens.profile import ProfileView
from awgbot.bot.store.peermenu import PeerMenu
from awgbot.common import codeform
from awgbot.proto.dispatch import current_call
from tests import botkit
from tests.fakeagent import MOMENT, FakeAgent
from tests.screens import base, harness

pytestmark = pytest.mark.unit

INSTALL = 4100           # аккаунт администратора по окружению установки (участника нет)
ADMIN_TG = 4242          # основной аккаунт участника-администратора
SECOND = 4243            # его второй аккаунт
PEER = 4300              # администратор второго сервера
SHARED = 4301            # администратор второго сервера — он же администратор этого
USER_TG = 5150           # пользователь со своим профилем
OTHER_TG = 5151          # второй аккаунт пользователя (не основной)
HOLDER_TG = 5160         # держатель переданных устройств
PENDING_TG = 5170        # профиль не активирован
SERVICE_TG = 5180        # служебная строка с этим аккаунтом
STRANGER = 8888

PROFILE, HOLDER_PROFILE, PENDING_PROFILE, SERVICE_PROFILE = 7, 8, 9, 3


def _who(actor: str, roles=(), profile=None, holder=None, participant=1) -> Who:
    return Who(actor=actor, participant=participant if roles or profile or holder else None, roles=list(roles),
               profile=profile, holder=holder, held=[], name="DUMMY")


PEOPLE = {
    ADMIN_TG: dict(roles=["admin"], profile=1), SECOND: dict(roles=["admin"], profile=1),
    PEER: dict(roles=["peer_admin"]), SHARED: dict(roles=["admin", "peer_admin"], profile=1),
    USER_TG: dict(roles=["user"], profile=PROFILE), OTHER_TG: dict(roles=["user"], profile=PROFILE),
    HOLDER_TG: dict(roles=["holder"], holder=HOLDER_PROFILE), PENDING_TG: dict(roles=["user"], profile=PENDING_PROFILE),
    SERVICE_TG: dict(roles=["user"], profile=SERVICE_PROFILE),
}


def _whoami() -> Who:
    actor = current_call().actor
    uid = int(actor.split(":", 1)[1])
    return _who(actor, **PEOPLE.get(uid, {}))


def _client(pid: int, tg: int, *, kind: str = "owner", state: str = "active", service: int = 0,
            tg_name: str = "U") -> Client:
    return Client(id=pid, tg_id=tg, name="DUMMY", device_limit=3, block_reason=0, is_service=service,
                  activation_status=state, invite_code=None, created_at=MOMENT, kind=kind, tg_name=tg_name,
                  tg_username="")


@pytest.fixture(autouse=True)
def _fresh_cache():
    whomod.cache.changed()
    yield
    whomod.cache.changed()


class World:
    def __init__(self, *, peers=frozenset({PEER, SHARED}), fence=True, pult=True, admin_code=True):
        self.fake = FakeAgent("client")
        self.fake.answer("access.whoami", _whoami)
        self.clients = {PROFILE: _client(PROFILE, USER_TG), HOLDER_PROFILE: _client(HOLDER_PROFILE, HOLDER_TG, kind="guest"),
                        PENDING_PROFILE: _client(PENDING_PROFILE, PENDING_TG, state="pending"),
                        SERVICE_PROFILE: _client(SERVICE_PROFILE, SERVICE_TG, service=1), 1: _client(1, ADMIN_TG)}
        self.looked: list[int] = []
        self.peers = frozenset(peers)
        self.menu = PeerMenu()                             # срок «👤 Меню пользователя» — как у хранилища бота
        self.mw = AccessMiddleware(self.fake.client(), client_of=self._client_of, install_admin=lambda: INSTALL,
                                   peer_admin_id=lambda: min(self.peers) if self.peers else 0,
                                   peer_admin_ids=lambda: self.peers, peer_menu=self.menu.active,
                                   fence=fence, pult=pult, admin_code=admin_code)

    def _client_of(self, pid: int):
        self.looked.append(pid)
        return self.clients.get(pid)

    def whoamis(self) -> int:
        return sum(1 for c in self.fake.calls if c.op == "access.whoami")

    async def say(self, uid: int, text: str | None = "привет", name: str = "U"):
        """(ответ охраны, data хендлера или None)."""
        seen: dict = {}

        async def handler(event, data):
            seen.update(data)
            return "HANDLED"
        user = User.model_construct(id=uid, is_bot=False, first_name=name, username=None)
        msg = Message.model_construct(message_id=1, text=text, chat=Chat.model_construct(id=uid, type="private"))
        out = await self.mw(handler, msg, {"event_from_user": user})
        return out, (seen if out == "HANDLED" else None)

    async def press(self, uid: int):
        """(ответ охраны, всплывашки человеку, data хендлера или None)."""
        seen: dict = {}

        async def handler(event, data):
            seen.update(data)
            return "HANDLED"
        session = harness.StubSession(uid, base.NOW, base.PEERS)
        cq = harness.callback_update(1, session, uid, "U", "menu").callback_query.as_(harness.make_bot(session))
        out = await self.mw(handler, cq, {"event_from_user": cq.from_user})
        toasts = [c.head for c in session.calls if c.head.startswith("~")]
        return out, toasts, (seen if out == "HANDLED" else None)


async def _role(world: World, uid: int, text: str = "привет"):
    _out, data = await world.say(uid, text)
    return None if data is None else data["role"]


# ── таблица ролей ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("uid, want", [
    (ADMIN_TG, "admin"), (SECOND, "admin"), (INSTALL, "admin"), (SHARED, "admin"), (PEER, "peer_admin"),
    (USER_TG, "client"), (HOLDER_TG, "invited"),
    (OTHER_TG, None), (PENDING_TG, None), (SERVICE_TG, None), (STRANGER, None),
])
async def test_the_role_comes_from_the_agent(uid, want):
    world = World(fence=False, pult=False)
    assert await _role(world, uid) == want


async def test_the_handler_data_carries_the_role_the_old_profile_the_answer_and_the_view():
    world = World(fence=False, pult=False)
    _out, data = await world.say(USER_TG)
    assert data["client"] is world.clients[PROFILE] and data["who"].profile == PROFILE
    assert isinstance(data["profile"], ProfileView) and data["profile"].id == PROFILE
    world.fake.calls.clear()
    _out, data = await world.say(HOLDER_TG)
    assert data["client"] is world.clients[HOLDER_PROFILE] and isinstance(data["profile"], ProfileView)
    assert {c.args["profile"] for c in world.fake.calls if c.op != "access.whoami"} == {HOLDER_PROFILE}, \
        "держателю — вид его профиля-держателя"
    for uid in (ADMIN_TG, PEER):
        _out, data = await world.say(uid)
        assert data["client"] is None and data["profile"] is None and data["who"].actor == f"telegram:{uid}"


async def test_the_view_of_the_own_profile_comes_in_one_batch():
    world = World(fence=False, pult=False)
    await world.say(USER_TG)
    reads = [c.op for c in world.fake.calls if c.op != "access.whoami"]
    assert sorted(reads) == ["subscription.get", "traffic.month", "users.get"]
    assert all(c.args == {"profile": PROFILE} for c in world.fake.calls if c.op != "access.whoami")


async def test_a_refused_read_of_the_view_leaves_the_role_and_no_view():
    world = World(fence=False, pult=False)
    world.fake.refuse("traffic.month", "failed", {"why": "no_profile"})
    _out, data = await world.say(USER_TG)
    assert data["role"] == "client" and data["profile"] is None


async def test_without_a_pair_row_the_peer_admin_role_does_not_count():
    """Участник с ролью администратора второго сервера без строки пары (гостевой экземпляр) — посторонний."""
    world = World(peers=frozenset(), fence=False, pult=False)
    assert await _role(world, PEER) is None
    assert await _role(world, PEER, "/start") == "activation"


# ── посторонний ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", ["/start", "/start DUMMYCODE", "/start@AwgTestBot", "/code DUMMYCODE",
                                  "/code@AwgTestBot DUMMYCODE"])
async def test_the_activation_commands_of_a_stranger_pass(text):
    world = World(fence=False, pult=False)
    out, data = await world.say(STRANGER, text)
    assert out == "HANDLED" and data["role"] == "activation" and data["client"] is None


@pytest.mark.parametrize("text", ["просто текст", "/startx", "/menu", None])
async def test_anything_else_from_a_stranger_is_silence(text):
    world = World(fence=False, pult=False)
    assert await world.say(STRANGER, text) == (None, None)


async def test_the_admin_code_from_a_stranger_goes_to_the_activation_only_where_it_is_taken():
    code = codeform.PREFIX["admin"] + "a" * codeform.CODE_BODY
    assert await _role(World(fence=False, pult=False), STRANGER, f"  {code} ") == "activation"
    assert await _role(World(fence=False, pult=False, admin_code=False), STRANGER, code) is None
    other = codeform.PREFIX["profile"] + "a" * codeform.CODE_BODY
    assert await _role(World(fence=False, pult=False), STRANGER, other) is None


async def test_a_stranger_button_is_silent():
    world = World(fence=False, pult=False)
    out, toasts, _ = await world.press(STRANGER)
    assert out is None and toasts == []


# ── ограждение и пульт ───────────────────────────────────────────────────────

@pytest.mark.parametrize("read", ["reserve.fenced", "reserve.pult"])
async def test_the_fence_and_the_pult_refuse_people_but_not_the_admins(read):
    world = World()
    world.fake.answer(read, True)
    out, toasts, _ = await world.press(USER_TG)
    assert out is None and len(toasts) == 1 and toasts[0].startswith("~!"), "человеку — не всплывашка с окном"
    out, toasts, _ = await world.press(STRANGER)
    assert out is None and len(toasts) == 1
    for uid, want in ((ADMIN_TG, "admin"), (INSTALL, "admin"), (PEER, "peer_admin")):
        assert await _role(world, uid) == want


async def test_the_fence_and_the_pult_differ_in_words():
    fenced, pult = World(), World()
    fenced.fake.answer("reserve.fenced", True)
    pult.fake.answer("reserve.pult", True)
    _o, a, _ = await fenced.press(USER_TG)
    _o, b, _ = await pult.press(USER_TG)
    assert len(a) == len(b) == 1 and a != b


async def test_the_fence_and_the_pult_are_asked_only_where_the_role_asks_them():
    world = World(fence=False, pult=False)
    world.fake.answer("reserve.fenced", True)
    world.fake.answer("reserve.pult", True)
    assert await _role(world, USER_TG) == "client"
    assert not [c for c in world.fake.calls if c.op.startswith("reserve.")]


@pytest.mark.parametrize("read", ["reserve.fenced", "reserve.pult"])
async def test_an_unanswered_fence_or_pult_lets_people_in(read):
    world = World()
    world.fake.refuse(read, "internal", {"rid": "DUMMY"})
    assert await _role(world, USER_TG) == "client"


async def test_the_fenced_message_is_answered_once_a_minute():
    world = World()
    world.fake.answer("reserve.fenced", True)
    session = harness.StubSession(USER_TG, base.NOW, base.PEERS)
    bot = harness.make_bot(session)

    async def handler(event, data):
        return "HANDLED"
    for n in range(3):
        msg = harness.message_update(n + 1, session, USER_TG, "U", "привет", n + 1).message.as_(bot)
        assert await world.mw(handler, msg, {"event_from_user": User(id=USER_TG, is_bot=False, first_name="U")}) is None
        if n == 1:
            world.mw._fenced_told[USER_TG] -= 61
    assert len([c for c in session.calls if c.head.startswith("+ send")]) == 2


# ── кэш ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("uid", [ADMIN_TG, USER_TG, HOLDER_TG, STRANGER])
async def test_the_second_event_in_the_term_goes_without_the_agent(uid):
    world = World(fence=False, pult=False)
    first = await _role(world, uid, "/start")
    calls, looked = len(world.fake.calls), list(world.looked)
    assert await _role(world, uid, "/start") == first
    assert len(world.fake.calls) == calls and world.looked == looked, "второе событие пошло к агенту или в базу"


_VIEW = ["users.get", "subscription.get", "traffic.month"]          # пачка чтений вида своего профиля
_GATES = ["reserve.fenced", "reserve.pult"]                          # ограждение и пульт — на каждое событие не администратора


@pytest.mark.parametrize("uid, first, again", [
    (ADMIN_TG, ["access.whoami"], []),
    (INSTALL, ["access.whoami"], []),
    (USER_TG, ["access.whoami", *_VIEW], []),
    (HOLDER_TG, ["access.whoami", *_VIEW], []),
    (STRANGER, ["access.whoami"], []),
    (PEER, ["access.whoami"], ["access.whoami"]),                    # роль второго сервера в память не кладётся
])
async def test_the_agent_calls_of_an_event_are_counted(uid, first, again):
    """Сколько раз событие человека ходит к агенту: первое — «кто я» (и вид профиля пользователю),
    следующее в сроке — ни разу, после сброса памяти — снова как первое."""
    world = World(fence=False, pult=False)
    ops = lambda: [c.op for c in world.fake.calls]                   # noqa: E731
    await world.say(uid, "/start")
    assert ops() == first
    world.fake.calls.clear()
    await world.say(uid, "/start")
    await world.say(uid, "/start")
    assert ops() == again * 2
    world.fake.calls.clear()
    whomod.cache.changed()
    await world.say(uid, "/start")
    assert ops() == first


@pytest.mark.parametrize("uid, first, again", [
    (ADMIN_TG, ["access.whoami"], []),
    (USER_TG, ["access.whoami", *_GATES, *_VIEW], _GATES),
    (STRANGER, ["access.whoami", *_GATES], _GATES),
    (PEER, ["access.whoami"], ["access.whoami"]),
])
async def test_the_agent_calls_of_an_event_under_the_gates_are_counted(uid, first, again):
    world = World()
    ops = lambda: [c.op for c in world.fake.calls]                   # noqa: E731
    await world.say(uid, "/start")
    assert ops() == first
    world.fake.calls.clear()
    await world.say(uid, "/start")
    assert ops() == again


async def test_a_dropped_cache_asks_the_agent_again():
    world = World(fence=False, pult=False)
    await world.say(USER_TG)
    assert world.whoamis() == 1
    whomod.cache.changed()                               # запись в базу агента (коммит) сбрасывает кэш
    await world.say(USER_TG)
    assert world.whoamis() == 2


async def test_the_cache_keeps_the_term(monkeypatch):
    world = World(fence=False, pult=False)
    t = [1000.0]
    monkeypatch.setattr(whomod.time, "monotonic", lambda: t[0])
    await world.say(USER_TG)
    t[0] += whomod.TTL_SECONDS - 1
    await world.say(USER_TG)
    assert world.whoamis() == 1
    t[0] += 2
    await world.say(USER_TG)
    assert world.whoamis() == 2


async def test_the_peer_admin_role_follows_the_user_menu_switch_without_waiting_for_the_term():
    world = World(fence=False, pult=False)
    world.clients[11] = _client(11, PEER)
    PEOPLE[PEER]["profile"] = 11
    try:
        assert await _role(world, PEER) == "peer_admin"
        world.menu.on(PEER)
        assert await _role(world, PEER) == "client", "переключение в меню пользователя ждало конца кэша"
        world.menu.off(PEER)
        assert await _role(world, PEER) == "peer_admin"
    finally:
        PEOPLE[PEER].pop("profile", None)


# ── имя аккаунта ─────────────────────────────────────────────────────────────

async def test_a_changed_account_name_is_written_by_the_person_himself_without_the_event_key():
    world = World(fence=False, pult=False)
    world.clients[PROFILE] = _client(PROFILE, USER_TG, tg_name="Old")
    _out, data = await world.say(USER_TG, name="New")
    done = [a for a in world.fake.acts if a.op == "identity.label_put"]
    assert len(done) == 1 and done[0].actor == f"telegram:{USER_TG}" and done[0].idem is None
    assert done[0].args == {"provider": "telegram", "subject": str(USER_TG), "label": "New", "handle": ""}
    assert world.looked.count(PROFILE) == 2, "после записи профиль не перечитан"


async def test_the_same_name_is_not_written_again():
    world = World(fence=False, pult=False)
    await world.say(USER_TG, name="U")
    assert not world.fake.acts


async def test_the_admin_name_is_written_only_on_his_main_account():
    world = World(fence=False, pult=False)
    world.clients[1] = _client(1, ADMIN_TG, tg_name="Old")
    await world.say(SECOND, name="New")
    assert not world.fake.acts, "имя второго аккаунта записано на профиль администратора"
    await world.say(ADMIN_TG, name="New")
    assert [a.args["subject"] for a in world.fake.acts] == [str(ADMIN_TG)]


async def test_a_refused_name_write_keeps_the_profile_and_the_event():
    """Отказ записи (решения базы пишет второй сервер) — имя не записано, событие идёт дальше."""
    world = World(fence=False, pult=False)
    world.clients[PROFILE] = _client(PROFILE, USER_TG, tg_name="Old")
    world.fake.refuse("identity.label_put", "internal", {"rid": "DUMMY"})
    out, data = await world.say(USER_TG, name="New")
    assert out == "HANDLED" and data["client"] is world.clients[PROFILE]


async def test_the_name_write_does_not_shift_the_key_of_the_handler_action():
    world = World(fence=False, pult=False)
    world.clients[PROFILE] = _client(PROFILE, USER_TG, tg_name="Old")
    router = Router()

    @router.callback_query(F.data == "go")
    async def go(cb, agent, role):
        await agent.devices.rename(11, "DUMMY")
    agent = world.mw.agent
    dp = botkit.dispatcher(agent, router)
    dp.message.outer_middleware(world.mw)
    dp.callback_query.outer_middleware(world.mw)
    chat = botkit.Chat(dp, USER_TG, name="New")
    await chat.press("go")
    keys = {a.op: a.idem for a in world.fake.acts}
    assert set(keys) == {"identity.label_put", "devices.rename"} and keys["identity.label_put"] is None
    # ключ нажатия — «чат:сообщение:данные:отпечаток показанного», действие обработчика — первое
    assert re.fullmatch(rf"{USER_TG}:1:go:[0-9a-f]{{12}}\.1", keys["devices.rename"])
