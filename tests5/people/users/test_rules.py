"""Правила операций users по договору: кому и через какой вход открыты, пределы имени, состав порта.

Цена ошибки: пользователь читает чужой профиль или переименовывает его сам; администратор правит профиль
с терминала мимо чата (в выпуске действия области — только из чата); заведение и удаление профиля
открываются с провода мимо сценариев `people` — и профиль уходит без своих устройств и сроков; имя длиннее
64 знаков ломает подписи экранов и журналы.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, HANDS, Rule, table
from awgbot.agent.users import api as users_api
from awgbot.agent.users import needs as users_needs
from awgbot.agent.users import model as users_model
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import kind_of, ops_of


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"users": users_api.Api}).items()}


def test_get_is_for_the_owner_of_the_profile_or_of_his_holder_profile(rules):
    """`self`: свой профиль или свой профиль-держатель — профиль владельца переданного держатель не читает."""
    assert rules["get"] == Rule(roles=HANDS, owning="self", arg="profile"), "правило users.get не «свой профиль»"


@pytest.mark.parametrize("op", ["list", "recipients", "admin", "service"])
def test_lists_of_profiles_are_for_the_admin_through_any_entry(rules, op):
    assert rules[op] == Rule(roles=ADMINS), f"users.{op}: чтение открыто не только администратору"


@pytest.mark.parametrize("op", ["invite", "name_put", "limit_put"])
def test_admin_actions_on_a_profile_come_from_the_chat_with_the_profile_as_target(rules, op):
    assert rules[op] == Rule(roles=ADMINS, arg="profile", via=CHAT, target="profile"), \
        f"users.{op}: не действие администратора из чата над профилем"


def test_person_is_for_the_admin_through_any_entry_and_for_the_adapter(rules):
    """Адресат события о профиле: адаптер интерфейса узнаёт, кому сказать, цель не доказывается."""
    assert rules["person"] == Rule(roles=ADMINS | ADAPTERS), "users.person открыта не администратору и адаптеру"


@pytest.mark.parametrize("op", ["of_participant", "owners", "create", "limit_raise", "activate", "remove",
                                "admin_ensure", "holder_ensure"])
def test_operations_for_modules_are_internal(rules, op):
    """Заведение и снятие профиля с провода — мимо сценариев `people` (срок, устройства, код)."""
    assert rules[op] == Rule(), f"users.{op} открыта с провода"


def test_the_contract_has_exactly_the_seventeen_operations():
    names = set(ops_of(users_api.Api, "users"))
    assert names == {"get", "list", "recipients", "admin", "of_participant", "service", "person", "owners", "invite",
                     "name_put", "limit_put", "create", "limit_raise", "activate", "remove", "admin_ensure",
                     "holder_ensure"}
    reads = {n for n in names if kind_of(ops_of(users_api.Api, "users")[n]) == "read"}
    assert reads == {"get", "list", "recipients", "admin", "of_participant", "service", "person", "owners"}


def test_users_serve_the_server_but_not_the_gateway():
    every = set(ops_of(users_api.Api, "users"))
    assert set(users_api.SERVED["server"]) == every
    assert users_api.SERVED["gateway"] == frozenset(), "профили попали в сборку шлюза"


def test_the_dependents_port_has_only_profile_leaving():
    """Строки соседей по профилю уходят портом: один метод с профилем, причиной и наследником."""
    methods = [n for n, _ in inspect.getmembers(users_needs.Dependents, inspect.isfunction) if not n.startswith("_")]
    assert methods == ["profile_leaving"]
    params = list(inspect.signature(users_needs.Dependents.profile_leaving).parameters)
    assert params == ["self", "profile", "why", "heir"]
    assert set(users_model.Leaving.__args__) == {"deleted", "upgraded"}   # type: ignore[attr-defined]


def test_there_is_no_mask_or_routing_on_the_profile():
    """Причины блокировки — у blocks, доступ через шлюзы — у routing: в строке профиля их нет."""
    fields = set(users_model.Profile.__dataclass_fields__)
    assert not fields & {"blocked", "routing", "block_reason", "mask"}
    assert "mask_put" not in set(ops_of(users_api.Api, "users"))


# ── пределы имени — кодеком провода ──────────────────────────────────────────

def _decode(op: str, **args: object) -> dict[str, object]:
    return MethodCodec(getattr(users_api.Api, op), owner="users").decode_params(args)


def test_a_name_of_64_signs_passes_the_wire():
    assert _decode("name_put", profile=7, name="я" * 64)["name"] == "я" * 64


@pytest.mark.parametrize("name", ["", "я" * 65], ids=["empty", "65"])
def test_an_empty_name_or_one_of_65_signs_is_invalid_on_the_wire(name):
    with pytest.raises(ApiError) as e:
        _decode("name_put", profile=7, name=name)
    assert e.value.name == "invalid", "имя вне пределов прошло провод"


def test_a_stored_title_may_be_empty_but_not_longer_than_64():
    """Пустое имя — у профиля администратора и профиля-держателя без подписи (слово подставит показ)."""
    assert _decode("holder_ensure", participant=3, name="")["name"] == ""
    with pytest.raises(ApiError):
        _decode("holder_ensure", participant=3, name="x" * 65)


@pytest.mark.parametrize("limit, ok", [(0, True), (10000, True), (-1, False), (10001, False)])
def test_the_seat_limit_bounds(limit, ok):
    if ok:
        assert _decode("limit_put", profile=7, device_limit=limit)["device_limit"] == limit
    else:
        with pytest.raises(ApiError):
            _decode("limit_put", profile=7, device_limit=limit)
