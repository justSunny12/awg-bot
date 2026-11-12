"""Договоры модулей users, devices, blocks, configs, peers: слова причин блокировки
совпадают с битами масок базы, каждая операция переносима проводом, операции
достройщиков кода и записи масок с провода закрыты.

Цена ошибки: слово причины, разошедшееся с битом, — модуль блокировок снимает
не ту причину и открывает доступ тому, кто должен быть закрыт; операция с типом,
который кодек не передаст, — отказ `invalid` на каждом вызове после сборки
модуля; достройщик или запись маски, открытые с провода, — активация чужого
профиля и снятие блокировки мимо модуля блокировок.
"""
from __future__ import annotations

import importlib

import pytest

from awgbot.agent.access.policy import POLICY
from awgbot.agent.blocks import masks
from awgbot.agent.blocks.model import BITS, HIDDEN
from awgbot.proto.codec import MethodCodec
from awgbot.proto.ops import ops_of

pytestmark = pytest.mark.unit

MODULES = ("users", "devices", "blocks", "configs", "peers")
# слово договора → имя бита в масках базы (у профиля и устройства биты одни)
NAMES = {"expiry": "EXPIRY", "traffic_device": "TRAFFIC_USER", "traffic_profile": "TRAFFIC_CLIENT",
         "admin_silent": "ADMIN_SILENT", "admin_notified": "ADMIN_NOTIFIED", "user": "USER", "paused": "PAUSED"}
# зовут только модули агента в своём процессе
OWN = ("users.claimed", "users.mask_put", "users.holder_ensure", "users.admin_ensure", "devices.claimed",
       "devices.mask_put", "devices.secret", "devices.wire", "devices.lost", "devices.quarantine",
       "blocks.device_put", "blocks.profile_put", "blocks.device_inherit", "blocks.device_follow", "configs.of_gateway",
       "peers.sweep", "peers.blocks_sync")


def _ops() -> dict[str, object]:
    out: dict[str, object] = {}
    for module in MODULES:
        api = importlib.import_module(f"awgbot.agent.{module}.api").Api
        out.update({f"{module}.{name}": fn for name, fn in ops_of(api, module).items()})
    return out


def test_the_reason_words_are_the_mask_bits_of_the_base():
    assert set(BITS) == set(NAMES)
    for word, name in NAMES.items():
        assert BITS[word] == int(getattr(masks.DeviceBlock, name)), word
    for word, name in NAMES.items():
        if hasattr(masks.ClientBlock, name):
            assert BITS[word] == int(getattr(masks.ClientBlock, name)), word
    assert sum(BITS.values()) == sum(int(b) for b in masks.DeviceBlock), "в масках есть бит без слова договора"


def test_the_hidden_reasons_are_the_ones_the_masks_hide_from_the_user():
    hidden = sum(BITS[w] for w in HIDDEN)
    full = sum(BITS.values())
    assert masks.visible_to_user_device(full) == full & ~hidden
    assert masks.visible_to_user_client(full) == full & ~hidden


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner=name.split(".")[0])


@pytest.mark.parametrize("name", OWN)
def test_the_operations_of_the_agent_itself_are_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name
