"""Ключи каналов из ключей линков (`agent/wire/keys.py`): строки доменов 4.2.0, один ключ у обеих сторон, разные
домены — разные ключи, ключ не по форме — `ValueError`.

Цена ошибки: другой вывод ключа у одной из сторон — канал молчит («подпись не сходится» на каждом слове);
один ключ на два канала — слово одного канала можно скормить другому (пересланный `claim` как слово канала);
принятый ключ не по форме — ключ канала из мусора.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.wire import envelope, keys
from awgbot.agent.wire.gwchan import sign
from tests5.wire import _vectors as V


def test_domain_strings_are_the_42_strings():
    assert keys.PERSON_LINK == b"awg-gw-bundle-v1"
    assert keys.TAG_PAIR == b"awgbot-pair-v1"
    assert keys.TAG_GUEST == b"awgbot-rsvlink-v1"
    assert keys.KEY_BYTES == 32


def test_derive_key_is_the_42_bundle_key():
    assert keys.derive_key(V.LINK_PRIV).hex() == V.DERIVE_KEY, "разошёлся с util/bundlecrypt.derive_key 4.2.0"


def test_pair_key_is_the_42_pair_key():
    assert keys.pair_key(V.LINK_PRIV).hex() == V.PAIR_KEY, "разошёлся с util/pairproto.pair_key 4.2.0"


def test_guest_key_is_the_42_guest_key():
    assert keys.guest_key(V.LINK_PSK).hex() == V.GUEST_KEY, "разошёлся с util/pairproto.guest_key 4.2.0"


def test_both_ends_of_a_link_derive_one_key():
    """Сервер держит закрытый ключ шлюзовой стороны в её конфиге, шлюз — в своём: одна строка — один ключ,
    в том числе с пробелами и переводом строки по краям, как её читают из файла."""
    a = keys.derive_key(V.LINK_PRIV)
    b = keys.derive_key(" " + V.LINK_PRIV + "\n")
    assert a == b and len(a) == 32
    assert keys.pair_key(V.LINK_PRIV) == keys.pair_key(V.LINK_PRIV + "\n")
    assert keys.guest_key(V.LINK_PSK) == keys.guest_key(V.LINK_PSK)


def test_different_domains_give_different_keys_of_one_secret():
    """Тот же секрет под разными доменами — разные ключи: канал шлюза, пара, гостевой канал, конверт, `GW1`."""
    got = {
        "derive": keys.derive_key(V.LINK_PRIV),
        "pair": keys.pair_key(V.LINK_PRIV),
        "guest": keys.guest_key(V.LINK_PRIV),
        "channel": envelope.channel_key(V.LINK_PRIV),
    }
    assert len(set(got.values())) == len(got), f"два канала с одним ключом: {got}"
    # подпись `GW1` не совпадает с подписью конверта тем же ключом линка (свой домен)
    tok = sign.sign(V.LINK_PRIV, V.UPLINK_PUB, "h", now=V.NOW)
    mac = tok.rsplit(".", 1)[1]
    payload = envelope.unb64u(tok[len(sign.PREFIX):].rsplit(".", 1)[0])
    import hashlib
    import hmac
    assert envelope.b64u(hmac.new(got["channel"], payload, hashlib.sha256).digest()[:20]) != mac


def test_different_link_keys_give_different_channel_keys():
    other = base64.b64encode(b"DUMMY-OTHER-LINK-PRIVATE-KEY-32!").decode()
    assert keys.derive_key(other) != keys.derive_key(V.LINK_PRIV)
    assert keys.pair_key(other) != keys.pair_key(V.LINK_PRIV)
    assert keys.guest_key(other) != keys.guest_key(V.LINK_PRIV)


@pytest.mark.parametrize("bad", ["", "not-base64!", base64.b64encode(b"\x01" * 31).decode(),
                                 base64.b64encode(b"\x01" * 33).decode()])
@pytest.mark.parametrize("fn", [keys.derive_key, keys.pair_key, keys.guest_key], ids=["derive", "pair", "guest"])
def test_a_key_not_of_the_form_is_a_value_error(fn, bad):
    with pytest.raises(ValueError):
        fn(bad)


def test_read_privkey_takes_the_interface_private_key_from_conf_lines():
    from awgbot.core.link.model import Conf
    conf = _conf(Conf, [("Interface", 0, "Address", "10.99.0.2/30"), ("Interface", 0, "PrivateKey", V.LINK_PRIV),
                        ("Peer", 0, "PublicKey", V.UPLINK_PUB)])
    assert keys.read_privkey(conf) == V.LINK_PRIV
    empty = _conf(Conf, [("Peer", 0, "PublicKey", V.UPLINK_PUB)])
    assert keys.read_privkey(empty) == "", "нет ключа — пусто, а не исключение"


def test_pubkey_of_is_x25519_of_the_private_key():
    assert keys.pubkey_of(V.LINK_PRIV) == V.PUBKEY_OF_LINK_PRIV, "разошёлся с util/wgkeys.pubkey_of 4.2.0"


def _conf(Conf, rows):
    """Строки `core.link.model.Conf` по договору службы хоста."""
    from tests5.wire.gwchan._make import conf_of
    return conf_of(rows)
