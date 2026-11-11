"""Unit: agent/kernel/keys — ключи и обфускация AmneziaWG для модулей агента.

Прежние имена (`awgbot.util.wgkeys`, `awgbot.util.wgconf.pubkey_of`) —
реэкспорт тех же объектов: подмена в тестах по любому из имён видна вызывающим
обоих, а поведение у прежних и новых мест вызова одно."""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.kernel import keys
from awgbot.util import wgconf, wgkeys

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("name", ["OBF_KEYS", "keypair", "obfuscation", "psk", "pubkey_of"])
def test_the_old_wgkeys_names_are_the_kernel_objects(name):
    assert getattr(wgkeys, name) is getattr(keys, name)


def test_the_old_wgconf_pubkey_of_is_the_kernel_lenient_variant():
    assert wgconf.pubkey_of is keys.pubkey_or_empty


def test_the_public_key_derives_from_the_private_one():
    priv, pub = keys.keypair()
    assert keys.pubkey_of(priv) == pub == keys.pubkey_or_empty(priv)
    assert len(base64.b64decode(pub)) == 32


@pytest.mark.parametrize("junk", ["", "DUMMY", base64.b64encode(b"\xab" * 31).decode(), None])
def test_not_a_key_is_empty_leniently_and_an_error_strictly(junk):
    assert keys.pubkey_or_empty(junk) == ""
    with pytest.raises(ValueError):
        keys.pubkey_of(junk)


def test_the_obfuscation_keeps_s1_plus_56_apart_from_s2_and_names_every_key():
    for _ in range(200):
        obf = keys.obfuscation()
        assert tuple(obf) == keys.OBF_KEYS
        assert int(obf["S1"]) + 56 != int(obf["S2"])
