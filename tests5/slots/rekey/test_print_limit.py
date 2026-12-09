"""Отпечаток ключей смены на стороне сервера режется пределом словаря (`proto.types.KeyPrint`).

Цена ошибки: запись смены с отпечатком длиннее предела роняет ответ `slots.rekey_state` кодеком — карточка слота
не открывается.
"""
from __future__ import annotations

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.rekey import _rec
from awgbot.proto.codec import MethodCodec

from ..join._make import Session, first_of

LONG = "ab12 cd34 ef5678"                        # 16 знаков: прежний срез записи


def test_a_long_print_in_the_record_is_cut_to_the_limit_and_passes_the_codec(w):
    gw = w.slot(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    with w.acts():
        w.slots.rekey(1)
    first_of(s.read(), "link_next")
    ctx = w.built.api._ctx
    with ctx.store.tx():
        _rec.put(ctx, 1, {**_rec.get(ctx, 1), "fp": LONG})
    got = w.slots.rekey_state(1)
    assert got.stage and got.print == "ab12 cd34"
    MethodCodec(slots_api.Api.rekey_state, owner=slots_api.__name__).encode_result(got)
