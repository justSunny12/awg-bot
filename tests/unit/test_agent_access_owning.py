"""Модуль прав агента: право на цель — правило владения записи политики, после
разбора аргументов.

`profile` — названный профиль свой; `device` — устройство своё (его
профиль-владелец — свой профиль актора) или переданное (его профиль-держатель —
профиль-держатель актора); администратор и администратор второго сервера
проходят всегда. Чужая, несуществующая, неназванная цель — одно `owner`.

Цена ошибки: чужой профиль, принятый за свой, — пользователь правит чужие
устройства; разные отказы на «чужое» и «нет такого» — по ответам перебираются
номера чужих профилей; профиль-держатель, принятый за свой профиль, — тот,
кому передали одно устройство, распоряжается профилем его хозяина.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import NO_RULE, OWNER
from awgbot.agent.access.policy import Rule
from awgbot.proto.errors import ApiError
from tests.accessstand import (FOREIGN_DEVICE, FOREIGN_PROFILE, HELD_DEVICE, HOLDER_PROFILE, OWN_DEVICE, SESSION,
                               USER_PROFILE, AccessStand, op)

pytestmark = pytest.mark.unit

ANYONE_WITH_A_PROFILE = frozenset({"user", "holder", "admin", "peer_admin"})
POLICY = {
    "t.profile": Rule(roles=ANYONE_WITH_A_PROFILE, owning="profile", arg="profile", target="profile"),
    "t.device": Rule(roles=ANYONE_WITH_A_PROFILE, owning="device", arg="device", target="device"),
    "t.owned": Rule(roles=ANYONE_WITH_A_PROFILE, owning="owned", arg="device", target="device"),
    "t.free": Rule(roles=frozenset({"user"})),
    "t.unnamed": Rule(roles=ANYONE_WITH_A_PROFILE, owning="profile"),
}
STAFF_KINDS = ("admin_tg", "admin_cli", "peer_admin", "key_admin")
NOWHERE = 999


@pytest.fixture(scope="module")
def stand(tmp_path_factory):
    s = AccessStand(tmp_path_factory.mktemp("owning") / "a.db", policy=POLICY)
    yield s
    s.close()


def check(stand: AccessStand, kind: str, name: str, kwargs: dict) -> str | None:
    actor = stand.people.actors[kind]
    try:
        stand.access.authorize_args(SESSION, actor, op(name), kwargs)
    except ApiError as e:
        assert e.name == "denied" and set(e.data) == {"why"}, e
        return str(e.data["why"])
    return None


# ── профиль ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, target, want", [
    ("user", USER_PROFILE, None),
    ("key_user", USER_PROFILE, None),
    ("user", FOREIGN_PROFILE, OWNER),
    ("user", NOWHERE, OWNER),
    ("holder", HOLDER_PROFILE, OWNER),          # профиль-держатель — не свой профиль
    ("holder", USER_PROFILE, OWNER),
    ("stranger", USER_PROFILE, OWNER),
    ("guest", USER_PROFILE, OWNER),
    ("nobody", USER_PROFILE, OWNER),
])
def test_a_profile_target_is_only_the_actors_own_profile(stand, kind, target, want):
    assert check(stand, kind, "t.profile", {"profile": target}) == want


@pytest.mark.parametrize("kind", STAFF_KINDS)
@pytest.mark.parametrize("target", [USER_PROFILE, FOREIGN_PROFILE, NOWHERE])
def test_administrators_pass_the_profile_rule_on_any_profile(stand, kind, target):
    assert check(stand, kind, "t.profile", {"profile": target}) is None


# ── устройство ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, target, want", [
    ("user", OWN_DEVICE, None),
    ("key_user", OWN_DEVICE, None),
    ("holder", HELD_DEVICE, None),               # переданное ему
    ("user", HELD_DEVICE, OWNER),                # у переданного устройства хозяин — другой профиль
    ("user", FOREIGN_DEVICE, OWNER),
    ("user", NOWHERE, OWNER),
    ("holder", OWN_DEVICE, OWNER),
    ("holder", FOREIGN_DEVICE, OWNER),
    ("holder", NOWHERE, OWNER),
    ("stranger", OWN_DEVICE, OWNER),
    ("guest", HELD_DEVICE, OWNER),
])
def test_a_device_target_is_own_or_handed_over(stand, kind, target, want):
    assert check(stand, kind, "t.device", {"device": target}) == want


@pytest.mark.parametrize("kind", STAFF_KINDS)
@pytest.mark.parametrize("target", [OWN_DEVICE, HELD_DEVICE, FOREIGN_DEVICE, NOWHERE])
def test_administrators_pass_the_device_rule_on_any_device(stand, kind, target):
    assert check(stand, kind, "t.device", {"device": target}) is None


@pytest.mark.parametrize("kind, target, want", [
    ("user", OWN_DEVICE, None),
    ("key_user", OWN_DEVICE, None),
    ("holder", HELD_DEVICE, OWNER),              # переданным распоряжается хозяин, не держатель
    ("user", HELD_DEVICE, OWNER),
    ("user", FOREIGN_DEVICE, OWNER),
    ("holder", OWN_DEVICE, OWNER),
    ("user", NOWHERE, OWNER),
    ("stranger", OWN_DEVICE, OWNER),
])
def test_an_owned_target_is_a_device_of_the_actors_own_profile_only(stand, kind, target, want):
    """Удалить устройство или передать его дальше вправе хозяин: держатель, принятый за
    хозяина, удалил бы чужое устройство или отдал бы его третьему."""
    assert check(stand, kind, "t.owned", {"device": target}) == want


@pytest.mark.parametrize("kind", STAFF_KINDS)
@pytest.mark.parametrize("target", [OWN_DEVICE, HELD_DEVICE, FOREIGN_DEVICE, NOWHERE])
def test_administrators_pass_the_owned_rule_on_any_device(stand, kind, target):
    assert check(stand, kind, "t.owned", {"device": target}) is None


def test_the_device_of_the_holders_owner_is_not_handed_over_by_the_profile(stand):
    """Держателю передано устройство профиля 51 — не другие устройства того же профиля."""
    stand.owners.devices[43] = (51, None)
    try:
        assert check(stand, "holder", "t.device", {"device": 43}) == OWNER
    finally:
        del stand.owners.devices[43]


# ── цель не названа ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("kwargs", [{}, {"profile": None}, {"profile": "50"}, {"profile": 50.0},
                                    {"profile": True}, {"profile": 0}, {"profile": -50}, {"other": 50}])
@pytest.mark.parametrize("kind", ["user", "admin_cli", "peer_admin"])
def test_a_missing_or_non_integer_target_is_the_same_refusal_for_everybody(stand, kwargs, kind):
    assert check(stand, kind, "t.profile", kwargs) == OWNER


def test_a_record_with_an_owning_rule_but_no_argument_refuses(stand):
    for kind in ("user", "admin_cli"):
        assert check(stand, kind, "t.unnamed", {"profile": USER_PROFILE}) == OWNER


def test_refusals_for_foreign_and_missing_targets_are_identical(stand):
    seen = set()
    for name, arg, target in (("t.profile", "profile", FOREIGN_PROFILE), ("t.profile", "profile", NOWHERE),
                              ("t.device", "device", FOREIGN_DEVICE), ("t.device", "device", NOWHERE)):
        with pytest.raises(ApiError) as e:
            stand.access.authorize_args(SESSION, "telegram:500", op(name), {arg: target})
        seen.add((e.value.name, tuple(sorted(e.value.data.items())), str(e.value)))
    assert len(seen) == 1


# ── без правила владения ─────────────────────────────────────────────────────

def test_a_record_without_an_owning_rule_does_not_look_at_the_arguments(stand):
    stand.ident.lookups.clear()
    stand.owners.calls.clear()
    for kind in ("user", "stranger", "nobody"):
        assert check(stand, kind, "t.free", {"profile": FOREIGN_PROFILE, "anything": object()}) is None
    assert stand.ident.lookups == [] and stand.owners.calls == []


def test_an_operation_without_a_record_is_refused_here_too(stand):
    assert check(stand, "admin_cli", "t.nothing", {"profile": USER_PROFILE}) == NO_RULE


def test_one_lookup_per_check_and_all_under_one_snapshot(stand):
    stand.ident.lookups.clear()
    stand.owners.calls.clear()
    assert check(stand, "holder", "t.device", {"device": HELD_DEVICE}) is None
    assert [x[:2] for x in stand.ident.lookups] == [("telegram", "600")]
    assert [c[:2] for c in stand.owners.calls] == [("profile_of", stand.people.holder), ("device_owners", HELD_DEVICE)]
    assert all(inside for *_, inside in stand.ident.lookups + stand.owners.calls)
    stand.ident.lookups.clear()
    stand.owners.calls.clear()
    assert check(stand, "user", "t.profile", {"profile": "50"}) == OWNER
    assert stand.ident.lookups == [] and stand.owners.calls == [], "цель не названа — участника не ищем"
