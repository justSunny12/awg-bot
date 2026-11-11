"""Договоры модулей firewall, sshaccess, resolver и health: каждая операция
переносима проводом, такты и операции «модуль — модулю» с провода закрыты,
фильтр без пробы включается только из чата, срок пробы — в пределах службы хоста.

Цена ошибки: включение фильтра без пробы с терминала — человек, вошедший по SSH,
запирает себя ошибкой в списке; такт, открытый с провода, — чужая рука закрывает
запись пробы или сдвигает серии тревог; срок пробы шире, чем принимает служба
хоста, — отказ на постановке вместо отказа на входе.
"""
from __future__ import annotations

import importlib
import typing

import pytest

from awgbot.agent.access.policy import POLICY
from awgbot.agent.firewall import model as fw
from awgbot.core.fw import model as core_fw
from awgbot.proto.codec import MethodCodec
from awgbot.proto.ops import ops_of
from awgbot.proto.types import Max, Min

pytestmark = pytest.mark.unit

MODULES = ("firewall", "sshaccess", "resolver", "health")
OWN = ("firewall.enabled", "firewall.due", "firewall.trial_attach", "firewall.tick", "firewall.told",
       "firewall.legacy_gate_retire", "sshaccess.tick", "resolver.for_migration", "resolver.on_migration_start",
       "resolver.on_promote", "resolver.on_cancel", "resolver.ensure_dropin", "resolver.tick", "health.observe",
       "health.resources", "health.resource_told", "health.started_put")


def _ops() -> dict[str, typing.Callable[..., object]]:
    out: dict[str, typing.Callable[..., object]] = {}
    for module in MODULES:
        api = importlib.import_module(f"awgbot.agent.{module}.api").Api
        out.update({f"{module}.{name}": fn for name, fn in ops_of(api, module).items()})
    return out


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner=name.split(".")[0])


@pytest.mark.parametrize("name", OWN)
def test_the_operations_of_the_agent_itself_are_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name


def test_the_filter_is_switched_on_without_a_trial_from_the_chat_only():
    assert POLICY["firewall.enable"].via == frozenset({"telegram"})
    assert POLICY["firewall.trial_start"].via == frozenset({"cli", "apikey"})
    assert not POLICY["firewall.confirm"].via and not POLICY["firewall.rollback"].via, \
        "подтверждение и откат — любым каналом"


def test_the_trial_term_is_exactly_what_the_host_service_takes():
    assert (fw.TRY_MIN, fw.TRY_MAX) == (core_fw.TRY_MIN, core_fw.TRY_MAX)
    limits = list(typing.get_args(fw.TrialSeconds)[1:])
    assert Min(fw.TRY_MIN) in limits and Max(fw.TRY_MAX) in limits


def test_every_operation_has_a_policy_record():
    assert set(_ops()) <= set(POLICY)
