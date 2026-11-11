"""Модуль прав агента: `whoami` — кто действует, его роли, профиль и
переданные ему устройства.

Цена ошибки: посторонний, получивший отказ вместо ответа без ролей, — клиент не
покажет ему, как предъявить код; роль, выведенная не из профиля, — меню
пользователя у того, у кого профиля нет; администратор второго сервера,
который здесь пользователь, с одной из двух ролей — он теряет либо свой VPN в
меню, либо пульт пары; чтения ответа вразнобой — роль одного мгновения с
профилем другого.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.access.api import Api
from awgbot.agent.access.model import ROLE, Who
from awgbot.agent.access.ops import Access, binding_of
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import same_signature
from tests.accessstand import HELD_DEVICE, HOLDER_PROFILE, USER_PROFILE, AccessStand
from tests.identstand import tg

pytestmark = pytest.mark.unit

CODEC = MethodCodec(Api.whoami, owner="access")


@pytest.fixture
def stand(tmp_path):
    s = AccessStand(tmp_path / "a.db")
    yield s
    s.close()


def who(stand: AccessStand, actor: str | None) -> Who:
    stand.actor = actor
    found = stand.access.whoami()
    wire = json.loads(json.dumps(CODEC.encode_result(found)))
    assert CODEC.decode_result(wire) == found
    return found


def test_the_executor_has_the_operation_of_the_contract_with_its_signature():
    same_signature("access.whoami", Api.whoami, Access.whoami)


@pytest.mark.parametrize("kind", ["stranger", "guest"])
def test_an_actor_without_a_participant_is_answered_without_roles(stand, kind):
    actor = stand.people.actors[kind]
    assert who(stand, actor) == Who(actor=actor, participant=None, roles=[], profile=None, holder=None, held=[],
                                    name="")


def test_an_actor_of_the_agent_itself_has_no_roles(stand):
    assert who(stand, "system:reserve").roles == []


def test_no_actor_at_all_is_refused(stand):
    stand.actor = None
    with pytest.raises(ApiError) as e:
        stand.access.whoami()
    assert (e.value.name, e.value.data) == ("denied", {"why": ROLE})


@pytest.mark.parametrize("kind", ["user", "key_user"])
def test_a_user_is_named_by_the_profile(stand, kind):
    assert who(stand, stand.people.actors[kind]) == Who(
        actor=stand.people.actors[kind], participant=stand.people.user, roles=["user"], profile=USER_PROFILE,
        holder=None, held=[], name="Вера")


def test_a_holder_gets_his_handed_over_devices_and_the_participant_label(stand):
    with stand.kernel.tx():
        stand.kernel.conn().execute("UPDATE participants SET name = 'Гость' WHERE id = ?", (stand.people.holder,))
    assert who(stand, "telegram:600") == Who(
        actor="telegram:600", participant=stand.people.holder, roles=["holder"], profile=None,
        holder=HOLDER_PROFILE, held=[HELD_DEVICE], name="Гость")


@pytest.mark.parametrize("kind", ["admin_tg", "admin_cli", "key_admin"])
def test_the_administrator_is_the_same_participant_from_every_provider(stand, kind):
    found = who(stand, stand.people.actors[kind])
    assert (found.participant, found.roles, found.profile, found.held) == (stand.people.admin, ["admin"], None, [])


def test_the_same_person_is_the_administrator_and_a_user(stand):
    stand.owners.profiles[stand.people.admin] = (1, None, "Анна")
    found = who(stand, "telegram:1")
    assert (found.roles, found.profile, found.name) == (["admin", "user"], 1, "Анна")
    assert who(stand, "cli:root").roles == ["admin", "user"]


def test_the_peer_administrator_who_is_a_user_here_has_both_roles(stand):
    stand.ids.ident.peer_admin_put([tg(500)])
    found = who(stand, "telegram:500")
    assert (found.participant, found.roles, found.profile, found.name) == (
        stand.people.user, ["peer_admin", "user"], USER_PROFILE, "Вера")
    assert who(stand, "telegram:900").roles == [], "у прежнего носителя роль снята"


def test_the_peer_administrator_without_a_profile_here(stand):
    assert who(stand, "telegram:900").roles == ["peer_admin"]


def test_the_holder_who_also_has_a_profile_has_both(stand):
    stand.owners.profiles[stand.people.holder] = (55, HOLDER_PROFILE, "Ира")
    found = who(stand, "telegram:600")
    assert (found.roles, found.profile, found.holder, found.held, found.name) == (
        ["user", "holder"], 55, HOLDER_PROFILE, [HELD_DEVICE], "Ира")


def test_a_revoked_key_is_a_stranger(stand):
    stand.ids.ident.apikey_revoke(stand.people.user_key)
    assert who(stand, stand.people.actors["key_user"]).participant is None


def test_a_long_profile_name_is_clipped_to_the_field(stand):
    stand.owners.profiles[stand.people.user] = (USER_PROFILE, None, "Я" * 300)
    assert who(stand, "telegram:500").name == "Я" * 128


def test_every_read_of_the_answer_is_one_lookup_under_one_snapshot(stand):
    who(stand, "telegram:600")
    assert [x[:2] for x in stand.ident.lookups] == [("telegram", "600")]
    assert [c[:2] for c in stand.owners.calls] == [("profile_of", stand.people.holder), ("held", HOLDER_PROFILE)]
    assert all(inside for *_, inside in stand.ident.lookups + stand.owners.calls)


def test_without_a_snapshot_of_the_kernel_the_reads_go_on_their_own(stand):
    plain = Access(identity=stand.ident, owners=stand.owners, actor=lambda: "telegram:500")
    assert plain.whoami().roles == ["user"]


@pytest.mark.parametrize("actor, bound", [
    ("telegram:500", ("telegram", "500")), ("cli:root", ("cli", "root")), ("apikey:ab12cd34", ("apikey", "ab12cd34")),
    ("guest:x", None), ("system:reserve", None), ("cli:user", None), ("telegram:abc", None), ("", None), (None, None),
])
def test_only_people_with_their_own_binding_are_looked_up(actor, bound):
    assert binding_of(actor) == bound
