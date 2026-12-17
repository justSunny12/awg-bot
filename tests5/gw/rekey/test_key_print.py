"""Отпечаток пары ключей — один предел у всех договоров (`proto.types.KeyPrint`, 9 знаков: «ab12 cd34»).

Цена ошибки: шлюз отдаёт отпечаток длиннее, чем принимает сервер, или запись с длинным отпечатком роняет ответ
`gw.rekey.state` кодеком.
"""
from __future__ import annotations

from typing import get_type_hints

from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.gw.rekey import model as rekey_model
from awgbot.agent.gw.rekey import ops as rekey_ops
from awgbot.agent.slots import model as slots_model
from awgbot.proto import types as wire
from awgbot.proto.codec import MethodCodec

LONG = "ab12 cd34 ef5678"                  # 16 знаков: прежний срез записи


def test_the_two_contracts_take_one_key_print():
    for cls, field in ((rekey_model.Rekey, "key_print"), (slots_model.Rekey, "print")):
        assert get_type_hints(cls, include_extras=True)[field] is wire.KeyPrint, cls


def test_a_long_print_in_the_record_is_cut_to_the_limit_and_passes_the_codec():
    got = rekey_ops.view({"phase": "ready", "fp": LONG})
    assert got is not None and got.key_print == "ab12 cd34"
    MethodCodec(rekey_api.Api.state, owner=rekey_api.__name__).encode_result(got)

