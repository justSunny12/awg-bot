"""Модуль прав агента: право на операцию по роли и поставщику — матрица
«операция × актор», выведенная из записей политики, а не выписанная руками.

Ожидание по записи: нет актора — `role`; операция не для всех и у актора нет
ни одной роли из записи (у операции для своих ролей нет вовсе) — `role`;
поставщик актора не из `via` — `via`; иначе можно.

Цена ошибки: пропущенная клетка — ключ API пользователя зовёт операцию
администратора или терминальную операцию через Telegram; `via` раньше `role` —
посторонний узнаёт по отказу, что операция есть и открыта кому-то с терминала;
операция для своих, открытая с провода, — клиент правит идентичность мимо
модулей, которые за неё отвечают.
"""
from __future__ import annotations

import itertools

import pytest

from awgbot.agent.access.model import NO_RULE, ROLE, VIA
from awgbot.agent.access.policy import POLICY, STAFF, Rule
from awgbot.proto.errors import ApiError
from tests.accessstand import SESSION, AccessStand, op, provider_of

pytestmark = pytest.mark.unit

KINDS = ("stranger", "user", "holder", "admin_tg", "admin_cli", "peer_admin", "key_user", "key_admin", "guest",
         "nobody")


@pytest.fixture(scope="module")
def stand(tmp_path_factory):
    s = AccessStand(tmp_path_factory.mktemp("access") / "a.db")
    yield s
    s.close()


def expected(rule: Rule, roles: frozenset[str] | None, provider: str) -> str | None:
    if roles is None:
        return ROLE
    if not rule.anyone and not rule.roles & roles:
        return ROLE
    if rule.via and provider not in rule.via:
        return VIA
    return None


def outcome(stand: AccessStand, name: str, actor: str | None) -> str | None:
    try:
        stand.access.authorize(SESSION, actor, op(name))
    except ApiError as e:
        assert e.name == "denied" and set(e.data) == {"why"}, e
        return str(e.data["why"])
    return None


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", sorted(POLICY))
def test_every_operation_of_the_policy_for_every_kind_of_actor(stand, name, kind):
    actor = stand.people.actors[kind]
    want = expected(POLICY[name], stand.people.roles[kind], provider_of(actor))
    assert outcome(stand, name, actor) == want, (name, kind)


def test_the_stand_knows_the_roles_the_module_derives(stand):
    """Матрица опирается на роли, которые стенд выписал сам; сверим их с ответом модуля."""
    for kind, actor in stand.people.actors.items():
        if actor is None:
            continue
        stand.actor = actor
        assert frozenset(stand.access.whoami().roles) == stand.people.roles[kind], kind


ROLE_SETS = (frozenset(), frozenset({"admin"}), frozenset({"user"}), frozenset({"holder"}),
             frozenset({"user", "holder"}), STAFF, frozenset({"peer_admin"}))
VIA_SETS = (frozenset(), frozenset({"telegram"}), frozenset({"cli"}), frozenset({"apikey"}),
            frozenset({"telegram", "apikey"}))
SHAPES = {f"x.r{i}": Rule(roles=r, anyone=a, via=v)
          for i, (r, a, v) in enumerate(itertools.product(ROLE_SETS, (False, True), VIA_SETS))}


def test_every_shape_of_record_for_every_kind_of_actor(tmp_path):
    """Записи всех видов, каких в политике сегодня нет: кому можно × для всех × через кого."""
    s = AccessStand(tmp_path / "a.db", policy=SHAPES)
    try:
        wrong = []
        for (name, rule), kind in itertools.product(SHAPES.items(), KINDS):
            actor = s.people.actors[kind]
            want = expected(rule, s.people.roles[kind], provider_of(actor))
            got = outcome(s, name, actor)
            if got != want:
                wrong.append((rule, kind, got, want))
        assert not wrong, wrong[:5]
    finally:
        s.close()


def test_an_operation_without_a_record_is_closed_to_everybody(stand):
    for actor in stand.people.actors.values():
        assert outcome(stand, "identity.nonexistent", actor) == NO_RULE
        assert outcome(stand, "whatever", actor) == NO_RULE


def test_without_the_role_the_refusal_says_role_whatever_the_provider(stand):
    """Терминальная операция: кто роли не имеет, не узнаёт, что её зовут с терминала."""
    p = stand.people.actors
    for kind in ("stranger", "user", "holder", "peer_admin", "key_user", "guest"):
        assert outcome(stand, "identity.apikey_issue", p[kind]) == ROLE, kind
    for kind in ("admin_tg", "key_admin"):
        assert outcome(stand, "identity.apikey_issue", p[kind]) == VIA, kind
    assert outcome(stand, "identity.apikey_issue", p["admin_cli"]) is None


def test_a_code_is_presented_by_anybody_but_only_from_telegram(stand):
    p = stand.people.actors
    for kind in ("stranger", "user", "holder", "admin_tg", "peer_admin"):
        assert outcome(stand, "identity.claim", p[kind]) is None, kind
    for kind in ("admin_cli", "key_user", "key_admin", "guest"):
        assert outcome(stand, "identity.claim", p[kind]) == VIA, kind


def test_one_lookup_of_the_participant_per_check_and_none_when_the_record_needs_none(stand):
    stand.ident.lookups.clear()
    stand.owners.calls.clear()
    outcome(stand, "identity.apikey_list", "cli:root")
    assert [x[:2] for x in stand.ident.lookups] == [("cli", "root")]
    assert [c[0] for c in stand.owners.calls] == ["profile_of"]
    assert all(inside for *_, inside in stand.ident.lookups + stand.owners.calls), "чтения одной проверки — под снимком"
    stand.ident.lookups.clear()
    stand.owners.calls.clear()
    for name in ("access.whoami", "identity.claim", "identity.get", "nothing.here"):
        outcome(stand, name, "telegram:500")
    assert stand.ident.lookups == [] and stand.owners.calls == [], "открытой всем и закрытой всем роли не нужны"


def test_actors_without_a_binding_are_never_looked_up(stand):
    stand.ident.lookups.clear()
    for actor in ("guest:x", "system:reserve", "мусор", "telegram:", "telegram:0"):
        assert outcome(stand, "identity.apikey_list", actor) == ROLE
    assert stand.ident.lookups == []
