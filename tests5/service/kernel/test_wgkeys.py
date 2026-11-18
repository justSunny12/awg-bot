"""Новые ключи WireGuard (`kernel/wgkeys.py`): пара ключей и общий ключ.

Цена ошибки: открытый ключ, не отвечающий закрытому, — пир, который никогда не подключится; повторяющийся или
короткий ключ — чужой трафик читается.
"""
from __future__ import annotations

import base64

from nacl.bindings import crypto_scalarmult_base

from awgbot.agent.kernel import wgkeys
from awgbot.proto.types import SHAPES, WgKey, WgPriv


def test_the_public_key_is_the_one_of_the_private_key():
    private, public = wgkeys.keypair()
    assert SHAPES[WgPriv](private) and SHAPES[WgKey](public), "ключ не по форме провода"
    assert base64.b64encode(crypto_scalarmult_base(base64.b64decode(private))).decode() == public


def test_every_call_gives_new_keys():
    pairs = {wgkeys.keypair() for _ in range(8)}
    shared = {wgkeys.psk() for _ in range(8)}
    assert len(pairs) == 8 and len(shared) == 8, "ключи повторились"
    assert len({p for p, _ in pairs} & shared) == 0


def test_the_shared_key_is_thirty_two_bytes_in_the_wire_form():
    key = wgkeys.psk()
    assert SHAPES[WgPriv](key) and len(base64.b64decode(key)) == wgkeys.KEY_BYTES == 32
