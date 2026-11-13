"""Слова отказов модуля слотов (bot/texts/refusals/slots.py) — те же, что говорил прежний слой.

- «что мешает включить SMB в туннеле» по коду договора — те же слова, что у тела агента для этого
  кода (всплывашка диалога тумблера);
- отказ тумблера — слова из `data.detail` отказа как есть (прежде — текст исключения);
- слота нет у подписи и предпочтения — прежнее «такого шлюза нет»;
- каждый ключ таблицы — операция договора слотов и причина из его перечня.

Цена ошибки: другие слова на том же отказе — администратор не узнаёт знакомую причину и не находит,
что чинить; ключ без операции — слова, которые никогда не скажутся.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as sm
from awgbot.agent.slots.mark import _remove
from awgbot.agent.slots.smb._smb import blocker
from awgbot.bot import texts
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import slots as words
from awgbot.proto.ops import ops_of

pytestmark = pytest.mark.unit


def _chan(resolver: bool, admin: bool, flt: bool) -> SimpleNamespace:
    dns = SimpleNamespace(resolver_installed=lambda: resolver, admin_serving=lambda: admin, filter_on=lambda: flt)
    return SimpleNamespace(p=SimpleNamespace(dns=dns))


@pytest.mark.parametrize("state", [(False, True, True), (True, False, True), (True, True, False)])
def test_what_blocks_the_smb_toggle_is_said_as_the_body_says_it(state):
    said, code = blocker(_chan(*state))
    assert code in words.SMB_BLOCKED and words.SMB_BLOCKED[code] == said


def test_every_block_code_of_the_contract_has_words():
    import typing
    codes = set(typing.get_args(sm.SmbBlock)) - {""}
    assert set(words.SMB_BLOCKED) == codes


def test_a_refused_toggle_says_the_detail_as_it_is():
    detail = "Нужен свой резолвер: ⚙️ → 🖥 Сервер AWG → «🔒 Свой резолвер»"
    got = refusals.said("failed", {"why": "smb", "smb": "resolver", "detail": detail}, "slots.smb_tunnel_put")
    assert got is not None and got.text == detail and not got.markup


@pytest.mark.parametrize("op", ["slots.label", "slots.prefer"])
def test_a_missing_slot_is_the_former_words(op):
    got = refusals.said("failed", {"why": "no_slot"}, op)
    assert got is not None and got.text == texts.GATEWAY_GONE


def test_the_former_layer_said_the_same_about_a_missing_slot():
    rows = SimpleNamespace(gateway=lambda slot: None)
    with pytest.raises(ServiceError) as e:
        _remove.set_preferred(SimpleNamespace(p=SimpleNamespace(rows=rows)), 9)
    assert str(e.value) == words.GONE


def test_every_key_is_an_operation_and_a_reason_of_the_contract():
    ops = {f"slots.{n}" for n in ops_of(slots_api.Api, "slots")}
    reasons = {v for k, v in vars(sm).items() if k.isupper() and isinstance(v, str)}
    for op, why in words.WORDS:
        assert op in ops, op
        assert why in reasons, why
