"""«Кому сказать о профиле» с провода: ответ `users.person` и проверка диспетчера.

Цена ошибки: адаптер интерфейса не может назвать адресата события о профиле (владелец ↔ держатель) и
сообщение уходит в никуда; ответ о снятом профиле (без участника) не проходит провод и событие теряется;
пользователь читает адресата чужого профиля.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.access.model import table
from awgbot.agent.access.needs import Seen
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Person
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from tests5.people.access._make import Ports, access_stand, guard

ADMIN = Seen(participant=1, roles=["admin"], name="")
USER = Seen(participant=5, roles=[], name="")


# ── провод ───────────────────────────────────────────────────────────────────

def _round_trip(value: Person) -> object:
    codec = MethodCodec(users_api.Api.person, owner="users")
    return codec.decode_result(json.loads(json.dumps(codec.encode_result(value))))


@pytest.mark.parametrize("value", [
    Person(profile=7, name="Проба", participant=5, label="@probe", reachable=True, admin=False, service=False),
    Person(profile=9, name="", participant=None, label="", reachable=False, admin=False, service=False),
], ids=["with_participant", "removed_profile"])
def test_the_answer_passes_the_wire_equal_to_itself(value):
    assert _round_trip(value) == value


# ── диспетчер ────────────────────────────────────────────────────────────────

class _UsersImpl(users_api.Api):
    """Исполнитель договора — диспетчеру, чтобы собрать `Op` (тела не зовутся)."""


@pytest.fixture
def g(tmp_path):
    ports = Ports()
    people = {("cli", "root"): ADMIN, ("telegram", "100"): ADMIN, ("telegram", "500"): USER}
    ports.actors.answer_with("of_actor", lambda provider, subject: people.get((provider, subject)))
    ports.actors.answer("unclaimed", False)
    profiles = {1: (None, None, ""), 5: (50, None, "Проба")}
    ports.owners.answer_with("profile_of", lambda participant: profiles[participant])
    ports.owners.answer_with("held", lambda holder: [])
    st, _ = access_stand(tmp_path, rules=table({"users": users_api.Api}), ports=ports)
    return guard(st)


def _check(g, client: str, actor: str) -> None:
    disp = Dispatcher(classes=frozenset({"cli", "bot"}), primary=frozenset({"cli", "bot"}))
    disp.add("users", users_api.Api, _UsersImpl())
    op = disp.ops["users.person"]
    session = Session(client)
    g.authorize(session, actor, op)
    g.authorize_args(session, actor, op, {"profile": 7})


@pytest.mark.parametrize("client, actor", [("bot", "adapter:telegram"), ("bot", "telegram:100"),
                                           ("cli", "cli:root")], ids=["adapter", "admin_chat", "admin_terminal"])
def test_the_adapter_and_the_admin_pass(g, client, actor):
    _check(g, client, actor)


def test_a_user_is_refused_by_role(g):
    with pytest.raises(ApiError) as e:
        _check(g, "bot", "telegram:500")
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
