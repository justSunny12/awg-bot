"""Провод: ключ API в привете и права на цель операции после разбора аргументов.

Ключ предъявляется один раз, в привете; дальше сессия действует только актором
этого ключа. Права на цель («свой профиль», «своё устройство») проверяются
после разбора аргументов и только у тех, кого пропустила проверка роли.

Цена ошибки: сессия с ключом, назвавшая другого актора, — ключ пользователя с
правами терминала; привет с ключом, принятый исполнителем без ключей как
обычный, — клиент думает, что действует ключом, а действует классом; проверка
цели до проверки роли — посторонний узнаёт по отказу, годятся ли его аргументы.
"""
from __future__ import annotations

import pytest

from awgbot.proto import hello
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from tests.protokit import BOT_ACTOR, make_dispatcher, make_greeter

pytestmark = pytest.mark.unit

KEY = "awg_k7f2aa01_" + "s" * 43
KEY_ACTOR = "apikey:k7f2aa01"


def _owner(seen: list[str]):
    def key_owner(key: str) -> str:
        seen.append(key)
        if key != KEY:
            raise ApiError("denied", {"why": "key_unknown"})
        return KEY_ACTOR
    return key_owner


def _hello(d, s, **kw):
    part = kw.pop("part", s.client)
    return d.handle(s, Request("hello", hello.request_params(part, **kw), Meta(), 1))[0]


def _call(d, s, method, params, actor):
    return d.handle(s, Request(method, dict(params), Meta(actor, None, None, None, 0), 2))[0]


def _keyed(seen=None, **kw):
    seen = [] if seen is None else seen
    greeter = make_greeter(key_owner=_owner(seen), keyed=frozenset({"cli", "guest"}))
    return make_dispatcher(greeter=greeter, **kw)


# ── привет с ключом ──────────────────────────────────────────────────────────

def test_a_hello_without_a_key_is_the_same_on_the_wire():
    said = hello.request_params("cli")
    assert "key" not in said and set(said) == {"v", "build", "part", "role", "adapter"}
    assert hello.request_params("cli", key=KEY)["key"] == KEY


def test_a_session_greeted_with_a_key_acts_only_as_its_actor():
    seen: list[str] = []
    d, api = _keyed(seen)
    s = Session("cli")
    assert _hello(d, s, key=KEY).error is None
    assert seen == [KEY] and s.key_actor == KEY_ACTOR and s.greeted
    assert _call(d, s, "items.echo", {"n": 1}, KEY_ACTOR).result == 1
    for other in ("cli:root", "telegram:123", "apikey:other001", None):
        e = _call(d, s, "items.echo", {"n": 1}, other).error
        assert e is not None and e.name == "denied" and e.data == {"why": "actor"}, other


def test_a_session_without_a_key_cannot_name_a_key_actor():
    d, _ = _keyed()
    s = Session("cli")
    assert _hello(d, s).error is None and s.key_actor == ""
    assert _call(d, s, "items.echo", {"n": 1}, "cli:root").result == 1
    e = _call(d, s, "items.echo", {"n": 1}, KEY_ACTOR).error
    assert e is not None and e.name == "denied" and e.data == {"why": "actor"}


def test_a_wrong_key_refuses_the_hello_and_the_session_stays_ungreeted():
    d, _ = _keyed()
    s = Session("cli")
    e = _hello(d, s, key="awg_k7f2aa01_" + "x" * 43).error
    assert e is not None and e.name == "denied" and e.data == {"why": "key_unknown"}
    assert not s.greeted and s.key_actor == ""
    e = _call(d, s, "items.echo", {"n": 1}, "cli:root").error
    assert e is not None and e.data == {"why": "hello"}
    assert _hello(d, s, key=KEY).error is None and s.key_actor == KEY_ACTOR   # верный ключ тем же соединением — можно


@pytest.mark.parametrize("client", ["bot"])
def test_a_class_that_may_not_use_keys_is_refused_before_the_key_is_looked_at(client):
    seen: list[str] = []
    d, _ = _keyed(seen)
    s = Session(client)
    e = _hello(d, s, key=KEY).error
    assert e is not None and e.name == "denied" and e.data == {"why": "key"}
    assert seen == [] and not s.greeted, "ключ класса без права на ключи не должен доходить до сверки"


def test_an_executor_without_keys_refuses_a_keyed_hello_instead_of_dropping_the_key():
    d, _ = make_dispatcher()
    s = Session("cli")
    e = _hello(d, s, key=KEY).error
    assert e is not None and e.name == "denied" and e.data == {"why": "key"} and not s.greeted


def test_a_key_longer_than_the_limit_does_not_reach_the_owner():
    seen: list[str] = []
    d, _ = _keyed(seen)
    said = hello.request_params("cli")
    said["key"] = "awg_" + "k" * hello.KEY_MAX          # мимо кодека клиента: тот такой ключ не отправит
    e = d.handle(Session("cli"), Request("hello", said, Meta(), 1))[0].error
    assert e is not None and e.name == "invalid" and seen == []


def test_a_class_rule_cannot_name_key_actors():
    with pytest.raises(TypeError, match="apikey"):
        make_dispatcher(greeter=None, actor_rules={"cli": ("apikey:",)})


# ── права на цель ────────────────────────────────────────────────────────────

def test_the_target_check_gets_decoded_arguments_and_can_refuse():
    seen = []

    def authorize_args(session, actor, op, kwargs):
        seen.append((session.client, actor, op.name, dict(kwargs)))
        if kwargs.get("name") == "чужое":
            raise ApiError("denied", {"why": "owner"})

    d, api = make_dispatcher(greeter=None, authorize_args=authorize_args)
    s = Session("bot")
    assert _call(d, s, "items.add", {"name": "своё"}, BOT_ACTOR).error is None
    e = _call(d, s, "items.add", {"name": "чужое"}, BOT_ACTOR).error
    assert e is not None and e.name == "denied" and e.data == {"why": "owner"}
    assert api.runs.get("add") == 1, "отказ по цели — метод не исполняется"
    assert seen == [("bot", BOT_ACTOR, "items.add", {"name": "своё"}), ("bot", BOT_ACTOR, "items.add", {"name": "чужое"})]


def test_the_role_check_goes_first_and_hides_the_arguments_from_the_refused():
    """Кого не пропустила роль, тот не узнаёт, разобрались ли его аргументы и чья цель."""
    order = []

    def authorize(session, actor, op):
        order.append("role")
        raise ApiError("denied", {"why": "role"})

    def authorize_args(session, actor, op, kwargs):
        order.append("target")

    d, _ = make_dispatcher(greeter=None, authorize=authorize, authorize_args=authorize_args)
    s = Session("bot")
    for params in ({"name": "a"}, {"name": 7}, {"лишнее": 1}):
        e = _call(d, s, "items.add", params, BOT_ACTOR).error
        assert e is not None and e.name == "denied" and e.data == {"why": "role"}, params
    assert order == ["role"] * 3


def test_bad_arguments_are_refused_before_the_target_check():
    called = []
    d, _ = make_dispatcher(greeter=None, authorize_args=lambda *a: called.append(a))
    e = _call(d, Session("bot"), "items.add", {"name": 7}, BOT_ACTOR).error
    assert e is not None and e.name == "invalid" and called == []
