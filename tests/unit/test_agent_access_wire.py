"""Модуль прав агента на настоящем диспетчере: обе проверки, цель в журнале
действий из той же записи политики, привет с ключом API и настоящая
идентичность на пустой базе.

Цена ошибки: цель журнала не из записи политики — права проверены на одной
цели, а записано действие над другой; операция для своих, открытая какому-то
классу, — клиент правит идентичность мимо модулей; сессия с ключом
пользователя, прошедшая операцию администратора, — ключ API даёт больше, чем
его участнику; отозванный ключ, с которым ещё здороваются, — отобранный доступ
работает дальше.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import NO_RULE, OWNER, ROLE, VIA
from awgbot.agent.access.ops import Access, key_owner
from awgbot.agent.access.policy import POLICY, STAFF, Rule
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.clock import Clock
from awgbot.proto import hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import act, read
from tests.accessstand import HELD_DEVICE, HOLDER_PROFILE, OWN_DEVICE, USER_PROFILE, Owners, op
from tests.identstand import Stand, tg

pytestmark = pytest.mark.unit

CLASSES = frozenset({"bot", "cli", "guest"})
ACTOR_RULES = {"bot": ("telegram:",), "cli": ("cli:root",), "guest": ("guest:",)}
PARTS = {"bot": frozenset({"bot"}), "cli": frozenset({"cli"}), "guest": frozenset({"guest"})}


class Things:
    """Подставной модуль с целями: профиль, устройство, без цели."""

    def __init__(self) -> None:
        self.done: list[tuple[str, int]] = []

    @act
    def rename(self, profile: int, name: str) -> bool:
        self.done.append(("rename", profile))
        return True

    @act
    def unlink(self, device: int) -> bool:
        self.done.append(("unlink", device))
        return True

    @act
    def tidy(self) -> bool:
        self.done.append(("tidy", 0))
        return True

    @read
    def peek(self, profile: int) -> int:
        return profile


WITH_THINGS = {
    **POLICY,
    "things.rename": Rule(roles=frozenset({"user"}) | STAFF, owning="profile", arg="profile", target="profile"),
    "things.unlink": Rule(roles=frozenset({"user", "holder"}) | STAFF, owning="device", arg="device",
                          target="device"),
    "things.tidy": Rule(roles=STAFF),
    "things.peek": Rule(roles=frozenset({"user"}), owning="profile", arg="profile"),
}


class Agent:
    """Исполнитель агента в сборе: идентичность, права, журнал действий, привет с ключом."""

    def __init__(self, path, policy=WITH_THINGS) -> None:
        self.ids = Stand(path)
        self.kernel = self.ids.kernel
        with self.kernel.tx(immediate=True):
            tables.ensure_services(self.kernel.conn())
        self.ident = Identity(self.kernel, clock=Clock(now=lambda: self.ids.at), completes={"profile": lambda c: None,
                                                                                       "holder": lambda c: None})
        self.owners = Owners()
        self.access = Access(identity=self.ident, owners=self.owners, policy=policy, snapshot=self.kernel.snapshot)
        self.journal = ActionLog(self.kernel, target_of=self.access.target_of)
        greeter = hello.Greeter("agent", parts=PARTS, key_owner=key_owner(self.ident), keyed=frozenset({"cli"}))
        self.d = Dispatcher(classes=CLASSES, primary=CLASSES, greeter=greeter, actor_rules=ACTOR_RULES,
                            authorize=self.access.authorize, authorize_args=self.access.authorize_args,
                            on_act=self.journal.on_act, read_scope=self.kernel.snapshot)
        self.d.add("identity", identity_api.Api, self.ident)
        self.d.add("access", access_api.Api, self.access)
        self.things = Things()
        self.d.add("things", self.things)
        self.n = 0

    def session(self, client: str, key: str = "") -> tuple[Session, object]:
        s = Session(client)
        resp, _ = self.d.handle(s, Request("hello", hello.request_params(client, key=key), Meta(), 0))
        return s, resp.error

    def call(self, s: Session, method: str, params: dict, actor: str | None):
        self.n += 1
        resp, _ = self.d.handle(s, Request(method, dict(params), Meta(actor), self.n))
        return resp

    def lines(self) -> list[tuple]:
        return [tuple(r) for r in self.kernel.conn().execute("SELECT actor, op, target, outcome FROM action_log "
                                                             "ORDER BY id")]

    def close(self) -> None:
        self.ids.close()


@pytest.fixture
def agent(tmp_path):
    a = Agent(tmp_path / "a.db")
    yield a
    a.close()


def _why(resp) -> str | None:
    if resp.error is None:
        return None
    assert resp.error.name == "denied", resp.error
    return str(resp.error.data["why"])


def _people(a: Agent) -> dict[str, int]:
    """Администратор (Telegram и терминал), пользователь, держатель — как их заводит жизнь."""
    admin = a.ident.admin_put([tg(1)]).id
    s, _ = a.session("bot")
    code = a.ident.code_issue("profile", USER_PROFILE).code
    user = a.call(s, "identity.claim", {"code": code}, "telegram:500").result["participant"]
    code = a.ident.code_issue("holder", HELD_DEVICE).code
    holder = a.call(s, "identity.claim", {"code": code}, "telegram:600").result["participant"]
    a.owners.profiles[user] = (USER_PROFILE, None, "Вера")
    a.owners.profiles[holder] = (None, HOLDER_PROFILE, "")
    a.owners.holds[HOLDER_PROFILE] = [HELD_DEVICE]
    a.owners.devices[HELD_DEVICE] = (51, HOLDER_PROFILE)
    a.owners.devices[OWN_DEVICE] = (USER_PROFILE, None)
    return {"admin": admin, "user": user, "holder": holder}


# ── цель в журнале действий ──────────────────────────────────────────────────

def test_the_journal_names_the_target_of_the_same_policy_record(agent):
    _people(agent)
    start = len(agent.lines())
    bot, _ = agent.session("bot")
    cli, _ = agent.session("cli")
    assert agent.call(bot, "things.rename", {"profile": USER_PROFILE, "name": "x"}, "telegram:500").error is None
    assert agent.call(bot, "things.unlink", {"device": HELD_DEVICE}, "telegram:600").error is None
    assert agent.call(cli, "things.unlink", {"device": 777}, "cli:root").error is None
    assert agent.call(cli, "things.tidy", {}, "cli:root").error is None
    assert agent.lines()[start:] == [
        ("telegram:500", "things.rename", f"profile:{USER_PROFILE}", "ok"),
        ("telegram:600", "things.unlink", f"device:{HELD_DEVICE}", "ok"),
        ("cli:root", "things.unlink", "device:777", "ok"),
        ("cli:root", "things.tidy", "", "ok"),
    ]


def test_the_journal_follows_the_record_and_not_the_argument_name(tmp_path):
    """Запись без вида цели — строка без цели, хотя аргумент `profile` у операции есть."""
    policy = {**WITH_THINGS, "things.rename": Rule(roles=frozenset({"user"}), owning="profile", arg="profile")}
    a = Agent(tmp_path / "b.db", policy=policy)
    try:
        _people(a)
        bot, _ = a.session("bot")
        assert a.call(bot, "things.rename", {"profile": USER_PROFILE, "name": "x"}, "telegram:500").error is None
        assert a.lines()[-1] == ("telegram:500", "things.rename", "", "ok")
    finally:
        a.close()


def test_a_target_refused_by_ownership_is_not_run_and_not_journalled(agent):
    _people(agent)
    before = agent.lines()
    bot, _ = agent.session("bot")
    for method, params, actor in (("things.rename", {"profile": 52, "name": "x"}, "telegram:500"),
                                  ("things.unlink", {"device": OWN_DEVICE}, "telegram:600"),
                                  ("things.unlink", {"device": 999}, "telegram:500"),
                                  ("things.peek", {"profile": 52}, "telegram:500")):
        assert _why(agent.call(bot, method, params, actor)) == OWNER, method
    assert agent.things.done == [] and agent.lines() == before


def test_the_role_check_refuses_before_the_arguments_are_read(agent):
    _people(agent)
    bot, _ = agent.session("bot")
    for params in ({"profile": USER_PROFILE, "name": "x"}, {"profile": "мусор"}, {}):
        assert _why(agent.call(bot, "things.rename", params, "telegram:600")) == ROLE, params
        assert _why(agent.call(bot, "things.rename", params, "telegram:777")) == ROLE, params


def test_an_operation_for_the_agent_itself_is_closed_to_every_class(agent):
    people = _people(agent)
    admin_key = agent.ident.apikey_issue(people["admin"]).key
    sessions = [(agent.session("bot")[0], "telegram:1"), (agent.session("bot")[0], "telegram:500"),
                (agent.session("cli")[0], "cli:root"), (agent.session("guest")[0], "guest:x")]
    keyed, error = agent.session("cli", key=admin_key)
    assert error is None
    sessions.append((keyed, keyed.key_actor))
    # стенд несёт исполнение identity и access: операции прочих модулей ему неизвестны
    own = sorted(name for name, rule in POLICY.items()
                 if not rule.roles and not rule.anyone and name.startswith(("identity.", "access.")))
    assert own, "в политике есть операции для своих"
    for name in own:
        for s, actor in sessions:
            assert _why(agent.call(s, name, {}, actor)) == ROLE, (name, s.client, actor)


def test_an_operation_without_a_record_is_closed_on_the_wire(tmp_path):
    a = Agent(tmp_path / "b.db", policy={k: v for k, v in WITH_THINGS.items() if k != "things.tidy"})
    try:
        a.ident.admin_put([tg(1)])
        cli, _ = a.session("cli")
        assert _why(a.call(cli, "things.tidy", {}, "cli:root")) == NO_RULE
        assert a.things.done == []
    finally:
        a.close()


# ── target_of ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, kwargs, want", [
    ("things.rename", {"profile": 12, "name": "x"}, "profile:12"),
    ("things.unlink", {"device": 40}, "device:40"),
    ("things.unlink", {"device": True}, ""),
    ("things.unlink", {"device": "40"}, ""),
    ("things.unlink", {"device": 0}, ""),
    ("things.unlink", {}, ""),
    ("things.peek", {"profile": 12}, ""),                     # цель для прав без вида для журнала
    ("things.tidy", {"profile": 12}, ""),
    ("nothing.at_all", {"profile": 12}, ""),
])
def test_the_target_comes_from_the_record_and_only_as_a_number(agent, name, kwargs, want):
    assert agent.access.target_of(name, kwargs) == want


@pytest.mark.parametrize("name", sorted(POLICY))
def test_operations_of_the_policy_name_their_target_only_through_the_record(agent, name):
    rule = POLICY[name]
    kwargs = {rule.arg: 7} if rule.arg else {"profile": 7, "device": 7, "participant": 7}
    assert agent.access.target_of(name, kwargs) == (f"{rule.target}:7" if rule.target and rule.arg else "")


# ── привет с ключом на настоящей идентичности ────────────────────────────────

def test_a_key_issued_on_an_empty_base_greets_and_names_its_participant(agent):
    assert agent.ids.count("participants") == 0
    people = _people(agent)
    cli, error = agent.session("cli")
    assert error is None
    issued = agent.call(cli, "identity.apikey_issue", {"participant": people["user"]}, "cli:root").result
    keyed, error = agent.session("cli", key=issued["key"])
    assert error is None and keyed.key_actor == f"apikey:{issued['id']}"
    who = agent.call(keyed, "access.whoami", {}, keyed.key_actor).result
    assert (who["actor"], who["participant"], who["roles"], who["profile"]) == (
        keyed.key_actor, people["user"], ["user"], USER_PROFILE)
    # ключ пользователя — не терминал: операция администратора закрыта по роли
    assert _why(agent.call(keyed, "identity.apikey_list", {}, keyed.key_actor)) == ROLE
    assert _why(agent.call(keyed, "things.tidy", {}, keyed.key_actor)) == ROLE
    # и назвать другого актора сессия с ключом не может
    resp = agent.call(keyed, "identity.apikey_list", {}, "cli:root")
    assert (resp.error.name, resp.error.data) == ("denied", {"why": "actor"})
    assert agent.call(keyed, "things.rename", {"profile": USER_PROFILE, "name": "x"}, keyed.key_actor).error is None
    assert agent.lines()[-1] == (keyed.key_actor, "things.rename", f"profile:{USER_PROFILE}", "ok")


def test_an_administrator_key_has_the_role_but_terminal_operations_stay_on_the_terminal(agent):
    people = _people(agent)
    cli, _ = agent.session("cli")
    issued = agent.call(cli, "identity.apikey_issue", {"participant": people["admin"]}, "cli:root").result
    keyed, error = agent.session("cli", key=issued["key"])
    assert error is None
    assert agent.call(keyed, "access.whoami", {}, keyed.key_actor).result["roles"] == ["admin"]
    assert _why(agent.call(keyed, "identity.apikey_list", {}, keyed.key_actor)) == VIA
    assert agent.call(keyed, "things.tidy", {}, keyed.key_actor).error is None


def test_a_revoked_key_is_refused_at_hello(agent):
    people = _people(agent)
    cli, _ = agent.session("cli")
    issued = agent.call(cli, "identity.apikey_issue", {"participant": people["user"]}, "cli:root").result
    assert agent.session("cli", key=issued["key"])[1] is None
    assert agent.call(cli, "identity.apikey_revoke", {"key": issued["id"]}, "cli:root").result is True
    s, error = agent.session("cli", key=issued["key"])
    assert (error.name, error.data) == ("denied", {"why": "key_unknown"}) and not s.greeted


def test_a_key_from_the_bot_class_is_refused_before_it_is_verified(agent):
    people = _people(agent)
    key = agent.ident.apikey_issue(people["user"]).key
    used = agent.kernel.conn().execute("SELECT last_used_at FROM api_keys").fetchall()
    s, error = agent.session("bot", key=key)
    assert (error.name, error.data) == ("denied", {"why": "key"}) and not s.greeted
    assert agent.kernel.conn().execute("SELECT last_used_at FROM api_keys").fetchall() == used


def test_whoami_of_the_default_actor_is_the_actor_of_the_call(agent):
    _people(agent)
    bot, _ = agent.session("bot")
    assert agent.call(bot, "access.whoami", {}, "telegram:777").result["roles"] == []
    assert agent.call(bot, "access.whoami", {}, "telegram:500").result["name"] == "Вера"
    guest, _ = agent.session("guest")
    assert agent.call(guest, "access.whoami", {}, "guest:x").result["participant"] is None
    assert agent.access.authorize(Session("bot"), "telegram:777", op("access.whoami")) is None
