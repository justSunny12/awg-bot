"""Токен команды подключения `AWGJ1` (`gwchan/jointoken.py`): двоичная запись 4.2.0, отказы кодом.

Цена ошибки: другая двоичная запись `AWGJ1` — установщик на bash (`join_parse`) читает чужие смещения, шлюз
поднимает линк на мусоре.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from awgbot.agent.wire import envelope, keys, token as tw
from awgbot.agent.wire.gwchan import jointoken as jt
from tests5.wire import _vectors as V

TOK = jt.JoinToken(slot=3, version="5.0.0.1", join_id=V.JOIN_ID, expires=V.NOW + 3600, host="vpn.example.org",
                   link_port=51820, channel_port=8787, gw_addr="10.99.0.2", vps_pub=b"\x0a" * 32,
                   gw_priv=b"\x0b" * 32,
                   obf=tw.Obf(jc=4, jmin=40, jmax=70, s=(10, 20, 30, 40),
                              h=((100, 200), (300, 400), (500, 600), (700, 800))))


# ── AWGJ1 ────────────────────────────────────────────────────────────────────

def test_join_token_is_byte_for_byte_the_42_record():
    assert jt.encode(TOK) == V.JOIN_TOKEN, "двоичная запись команды подключения разошлась с util/jointoken 4.2.0"


def test_the_42_join_token_decodes_to_its_fields():
    assert jt.decode(V.JOIN_TOKEN) == TOK


@pytest.mark.parametrize("change", [dict(slot=64), dict(version="5.0.0"), dict(host="203.0.113.7"),
                                    dict(link_port=1, channel_port=65535), dict(gw_addr="10.255.255.254"),
                                    dict(expires=0)])
def test_join_token_round_trip(change):
    from dataclasses import replace
    tok = replace(TOK, **change)
    assert jt.decode(jt.encode(tok)) == tok


def test_join_token_has_no_secrets_beyond_the_link_keys():
    """В токене нет ни PSK, ни описателя администратора, ни токена бота: поля — ровно договорные."""
    from dataclasses import fields
    assert [f.name for f in fields(jt.JoinToken)] == ["slot", "version", "join_id", "expires", "host", "link_port",
                                                      "channel_port", "gw_addr", "vps_pub", "gw_priv", "obf"]


def test_join_token_refusals_by_code():
    with pytest.raises(tw.TokenError) as e:
        jt.decode("AWGP1." + V.JOIN_TOKEN[6:])
    assert e.value.why == "not_ours"
    broken = V.JOIN_TOKEN[:-3] + ("AAA" if V.JOIN_TOKEN[-3:] != "AAA" else "BBB")
    with pytest.raises(tw.TokenError) as e:
        jt.decode(broken)
    assert e.value.why == "damaged"
    short = tw.wrap(jt.PREFIX, bytes([1, 3]))
    with pytest.raises(tw.TokenError) as e:
        jt.decode(short)
    assert e.value.why == "damaged"
    raw = base64.urlsafe_b64decode(V.JOIN_TOKEN[6:] + "=" * (-len(V.JOIN_TOKEN[6:]) % 4))[:-4]
    newer = tw.wrap(jt.PREFIX, bytes([2]) + raw[1:])
    with pytest.raises(tw.TokenError) as e:
        jt.decode(newer)
    assert e.value.why == "newer"


@pytest.mark.parametrize("change,why", [(dict(version="5.0"), "version"), (dict(host="bad host"), "host"),
                                        (dict(vps_pub=b"\x01" * 31), "key"), (dict(gw_priv=b"\x01" * 33), "key")])
def test_encode_refuses_fields_not_of_the_form(change, why):
    from dataclasses import replace
    with pytest.raises(tw.TokenError) as e:
        jt.encode(replace(TOK, **change))
    assert e.value.why == why


def test_find_takes_the_token_out_of_the_command():
    cmd = f"curl -fsSL https://example.org/install.sh | sudo bash -s -- --join {V.JOIN_TOKEN}"
    assert jt.find(cmd) == V.JOIN_TOKEN and jt.find("no token") == ""


def test_cidr_of_the_link():
    assert jt.cidr(TOK) == "10.99.0.0/30"
