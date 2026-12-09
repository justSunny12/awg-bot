"""Отпечаток пары ключей — один предел у всех договоров (`proto.types.KeyPrint`, 9 знаков: «ab12 cd34»).

Цена ошибки: шлюз отдаёт отпечаток длиннее, чем принимает сервер, или запись с длинным отпечатком роняет ответ
`gw.rekey.state` кодеком, а в вопросе `gw.ask` — все висящие вопросы шлюза разом.
"""
from __future__ import annotations

from typing import get_type_hints

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.ask import model as ask_model
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.gw.rekey import model as rekey_model
from awgbot.agent.gw.rekey import ops as rekey_ops
from awgbot.agent.slots import model as slots_model
from awgbot.proto import types as wire
from awgbot.proto.codec import MethodCodec

from ._make import next_word, rekey_stand

LONG = "ab12 cd34 ef5678"                  # 16 знаков: прежний срез записи


def test_the_three_contracts_take_one_key_print():
    for cls, field in ((rekey_model.Rekey, "key_print"), (ask_model.LinkQ, "key_print"), (slots_model.Rekey, "print")):
        assert get_type_hints(cls, include_extras=True)[field] is wire.KeyPrint, cls


def test_a_long_print_in_the_record_is_cut_to_the_limit_and_passes_the_codec():
    got = rekey_ops.view({"phase": "asked", "fp": LONG})
    assert got is not None and got.key_print == "ab12 cd34"
    MethodCodec(rekey_api.Api.state, owner=rekey_api.__name__).encode_result(got)


def test_a_long_print_in_the_record_keeps_the_questions_of_the_gateway_encodable(tmp_path):
    _, _, p = rekey_stand(tmp_path)
    p.word("link_next", next_word())
    ctx = p.api._ctx
    with ctx.store.tx():
        ctx.store.put({**ctx.store.rec(), "fp": LONG})
    got = p.asker.pending()
    assert [(q.section, q.link.key_print if q.link else None) for q in got] == [("link", "ab12 cd34")]
    assert got[0].server_print == LONG, "сверка ответа берёт отпечаток записи целиком"
    MethodCodec(ask_api.Api.questions, owner=ask_api.__name__).encode_result(got)
