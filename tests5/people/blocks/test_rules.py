"""Правила операций blocks по договору, перечни причин, состав порта.

Цена ошибки: пользователь снимает блокировку администратора со своего устройства или закрывает чужое;
блокировку профиля с приостановкой можно поставить с провода мимо сценария `people` (приостановка не
встанет); держатель не видит, почему закрыт доступ на переданном, — или видит больше, чем раньше; бот
снова собирает маску битами.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, Rule, table
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks import model as blocks_model
from awgbot.proto.ops import ops_of

OPS = ops_of(blocks_api.Api, "blocks")


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"blocks": blocks_api.Api}).items()}


@pytest.mark.parametrize("op, want", [
    ("device", Rule(roles=HANDS, owning="device", arg="device")),
    ("devices", Rule(roles=USERS, owning="profile", arg="profile")),
    ("profile", Rule(roles=HANDS, owning="donor", arg="profile")),
    ("profiles", Rule(roles=ADMINS)),
    ("device_block", Rule(roles=HANDS, owning="device", arg="device", via=CHAT, target="device")),
    ("device_unblock", Rule(roles=HANDS, owning="device", arg="device", via=CHAT, target="device")),
])
def test_rules_open_to_people(rules, op, want):
    assert rules[op] == want, f"blocks.{op}: правило не по договору"


@pytest.mark.parametrize("op", ["closed", "profile_block", "profile_unblock", "device_put", "profile_put", "sync",
                                "profile_reasons", "device_reasons"])
def test_operations_for_modules_are_internal(rules, op):
    """Блокировка профиля — вход `people.block` (с приостановкой); следствия подписки — у владельцев."""
    assert rules[op] == Rule(), f"blocks.{op} открыта с провода"


def test_the_contract_has_the_sixteen_operations_and_serves_the_server():
    """Причин на переданных устройствах отдельным чтением нет: держателю их показывает профиль владельца.
    Все причины без среза по актору — только внутренними чтениями модулям агента."""
    assert set(OPS) == {"device", "devices", "profile", "profiles", "profile_reasons", "device_reasons",
                        "profiles_with", "pause_shown", "closed", "device_block", "device_unblock", "profile_block",
                        "profile_unblock", "device_put", "profile_put", "sync"}
    assert set(blocks_api.SERVED["server"]) == set(OPS)
    assert blocks_api.SERVED["gateway"] == frozenset()


def test_the_reasons_and_their_answer_order():
    assert typing.get_args(blocks_model.Reason) == (
        "expiry", "traffic_device", "traffic_profile", "admin_silent", "admin_notified", "user", "paused")
    assert set(typing.get_args(blocks_model.ManualDevice)) == {"admin_silent", "admin_notified", "user"}
    assert set(typing.get_args(blocks_model.ManualProfile)) == {"admin_silent", "admin_notified"}
    assert blocks_model.HIDDEN == frozenset({"admin_silent"})
    assert blocks_model.FROM_OWNER == frozenset({"expiry", "traffic_profile", "paused"})


def test_there_are_no_bits_masks_or_neighbour_ports_in_the_contract():
    """Как лежат причины в базе, договор не говорит; приостановку и срок `blocks` не спрашивает."""
    for name in ("BITS", "mask_of", "reasons_of"):
        assert not hasattr(blocks_model, name), f"{name} вернулся в договор"
    for name in ("Pauses", "Standing", "Tell", "Following"):
        assert not hasattr(blocks_api, name) and not hasattr(blocks_model, name)


def test_failure_codes():
    assert set(typing.get_args(blocks_model.Failed)) == {"no_profile", "no_device", "gateway", "admin_profile"}
    assert typing.get_args(blocks_model.Denied) == ("reason",)
