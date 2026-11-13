"""Договоры модулей slots и routing: каждая операция переносима проводом,
слоты ведёт только администратор, личный список адресов и переключатели — в
пределах своего, такт и пачка переключателей с провода закрыты.

Цена ошибки: операция слота, открытая пользователю, — он выпускает команду
подключения шлюза или снимает слот; личный список без правила цели — правка
чужого списка адресов; переключатель устройства без правила цели — доступ через
шлюзы на чужом устройстве; пачка переключателей с провода — то же в обход
проверки каждой цели.
"""
from __future__ import annotations

import importlib
import typing

import pytest

from awgbot.agent.access.policy import ADMINS, HANDS, POLICY, USERS
from awgbot.proto.codec import MethodCodec
from awgbot.proto.ops import ops_of

pytestmark = pytest.mark.unit

MODULES = ("slots", "routing")
OWN = ("routing.devices_put",)
OF_PROFILE = ("routing.counts", "routing.health")
# раздел и личный список — у держателя свои, на профиле-держателе
OF_SUBJECT = ("routing.domains", "routing.domains_add", "routing.domain_remove", "routing.domains_clear",
              "routing.panel", "routing.shown", "routing.subject_put")


def _ops() -> dict[str, typing.Callable[..., object]]:
    out: dict[str, typing.Callable[..., object]] = {}
    for module in MODULES:
        api = importlib.import_module(f"awgbot.agent.{module}.api").Api
        out.update({f"{module}.{name}": fn for name, fn in ops_of(api, module).items()})
    return out


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner=name.split(".")[0])


def test_every_operation_has_a_policy_record_and_no_record_is_left_without_an_operation():
    named = {n for n in POLICY if n.split(".")[0] in MODULES}
    assert named == set(_ops()), sorted(named ^ set(_ops()))


@pytest.mark.parametrize("name", sorted(n for n in _ops() if n.startswith("slots.")))
def test_the_slots_are_for_the_administrator_only(name):
    rule = POLICY[name]
    assert rule.roles == ADMINS and not rule.anyone and not rule.unclaimed, name


@pytest.mark.parametrize("name", OWN)
def test_the_operations_of_the_agent_itself_are_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name


@pytest.mark.parametrize("name", OF_PROFILE)
def test_the_list_and_the_counts_are_within_ones_own_profile(name):
    rule = POLICY[name]
    assert (rule.roles, rule.owning, rule.arg) == (USERS, "profile", "profile"), name


@pytest.mark.parametrize("name", OF_SUBJECT)
def test_the_section_and_the_list_are_within_ones_own_subject(name):
    rule = POLICY[name]
    assert (rule.roles, rule.owning, rule.arg) == (HANDS, "self", "profile"), name


def test_the_switch_of_a_device_is_for_its_owner_and_holder_on_that_device():
    rule = POLICY["routing.device_put"]
    assert (rule.roles, rule.owning, rule.arg) == (HANDS, "device", "device")


@pytest.mark.parametrize("name", ["routing.state", "routing.provision", "routing.switch", "routing.profiles_put",
                                  "routing.grantable", "routing.admin_shown", "routing.params", "routing.probe",
                                  "routing.lists_refresh"])
def test_the_whole_and_the_permission_are_for_the_administrator(name):
    assert POLICY[name].roles == ADMINS, name
