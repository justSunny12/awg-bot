"""Токен команды подключения `AWGJ1` (`gwchan/jointoken.py`) и токен пометки `GW1` (`gwchan/sign.py`): двоичная
запись и подпись 4.2.0, отказы кодом.

Цена ошибки: другая двоичная запись `AWGJ1` — установщик на bash (`join_parse`) читает чужие смещения, шлюз
поднимает линк на мусоре; другой ключ подписи `GW1` — сервер не признаёт устройство администратора шлюзом;
просроченный или подписанный чужим ключом `claim`, принятый за годный, — устройство чужого человека становится
шлюзом.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from awgbot.agent.wire import envelope, keys, token as tw
from awgbot.agent.wire.gwchan import jointoken as jt, sign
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


# ── GW1 ──────────────────────────────────────────────────────────────────────

def _gw1_key() -> bytes:
    """Ключ подписи `GW1` 4.2.0: sha256(«awgbot-gwsign-v1» ‖ derive_key) — `util/gwsign._key`."""
    return hashlib.sha256(b"awgbot-gwsign-v1" + keys.derive_key(V.LINK_PRIV)).digest()


def _forge(body: dict) -> str:
    payload = json.dumps(body, separators=(",", ":")).encode()
    return sign.PREFIX + envelope.b64u(payload) + "." + envelope.b64u(hmac.new(_gw1_key(), payload,
                                                                               hashlib.sha256).digest()[:20])


def test_a_42_claim_verifies():
    claim = sign.verify(V.LINK_PRIV, V.GW1, V.NOW + 10)
    assert claim == sign.Claim(pub=V.UPLINK_PUB, ts=V.NOW, nonce=V.GW1_NONCE, host="gw-host")


def test_a_42_claim_with_caps_still_verifies():
    """Лишнее поле подписанного тела (возможности 4.2.0) проверке не мешает."""
    assert sign.verify(V.LINK_PRIV, V.GW1_CAPS, V.NOW).pub == V.UPLINK_PUB


def test_sign_then_verify_and_the_key_is_the_42_key():
    tok = sign.sign(V.LINK_PRIV, V.UPLINK_PUB, "gw-host", now=V.NOW)
    assert tok.startswith(sign.PREFIX)
    body, mac = tok[len(sign.PREFIX):].rsplit(".", 1)
    payload = envelope.unb64u(body)
    assert envelope.b64u(hmac.new(_gw1_key(), payload, hashlib.sha256).digest()[:20]) == mac, \
        "подпись GW1 не ключом 4.2.0"
    data = json.loads(payload)
    assert data["act"] == "claim" and "caps" not in data, "в теле перечень возможностей"
    assert data["ts"] == V.NOW, "время токена — не `now` вызывающего"
    claim = sign.verify(V.LINK_PRIV, "text before " + tok + " after", data["ts"])
    assert claim.pub == V.UPLINK_PUB and claim.host == "gw-host" and len(claim.nonce) == 16


def test_two_signs_have_different_nonces():
    a = sign.verify(V.LINK_PRIV, sign.sign(V.LINK_PRIV, V.UPLINK_PUB, now=V.NOW), V.NOW)
    b = sign.verify(V.LINK_PRIV, sign.sign(V.LINK_PRIV, V.UPLINK_PUB, now=V.NOW), V.NOW)
    assert a.nonce != b.nonce


def test_sign_takes_the_time_from_the_caller():
    """Часов провод не читает: время токена — `now` вызывающего, обязательный аргумент."""
    import inspect
    assert inspect.signature(sign.sign).parameters["now"].default is inspect.Parameter.empty
    tok = sign.sign(V.LINK_PRIV, V.UPLINK_PUB, now=V.NOW + 0.9)
    assert sign.verify(V.LINK_PRIV, tok, V.NOW).ts == V.NOW


def test_host_is_limited():
    tok = sign.sign(V.LINK_PRIV, V.UPLINK_PUB, "h" * 200, now=V.NOW)
    assert len(sign.verify(V.LINK_PRIV, tok, V.NOW).host) <= sign.HOST_MAX


@pytest.mark.parametrize("dt,ok", [(0, True), (sign.MAX_AGE_SECONDS, True), (sign.MAX_AGE_SECONDS + 1, False),
                                   (-sign.FUTURE_SECONDS, True), (-sign.FUTURE_SECONDS - 1, False)])
def test_age_window(dt, ok):
    """Токен старше недели или из будущего дальше часа — просрочен."""
    if ok:
        assert sign.verify(V.LINK_PRIV, V.GW1, V.NOW + dt).ts == V.NOW
    else:
        with pytest.raises(sign.SignError) as e:
            sign.verify(V.LINK_PRIV, V.GW1, V.NOW + dt)
        assert e.value.why == "stale"


def test_another_link_key_is_signature():
    other = base64.b64encode(b"DUMMY-OTHER-LINK-PRIVATE-KEY-32!").decode()
    with pytest.raises(sign.SignError) as e:
        sign.verify(other, V.GW1, V.NOW)
    assert e.value.why == "signature"


def test_a_changed_byte_is_signature():
    body, mac = V.GW1[len(sign.PREFIX):].rsplit(".", 1)
    data = json.loads(envelope.unb64u(body))
    data["pub"] = "DUMMYotherPUBKEYdummyDUMMYdummyDUMMYdummy00="
    forged = sign.PREFIX + envelope.b64u(json.dumps(data, separators=(",", ":")).encode()) + "." + mac
    with pytest.raises(sign.SignError) as e:
        sign.verify(V.LINK_PRIV, forged, V.NOW)
    assert e.value.why == "signature"


def test_absent_and_damaged():
    with pytest.raises(sign.SignError) as e:
        sign.verify(V.LINK_PRIV, "no token here", V.NOW)
    assert e.value.why == "absent"
    with pytest.raises(sign.SignError) as e:
        sign.verify(V.LINK_PRIV, "GW1:@@@.@@@", V.NOW)
    assert e.value.why in ("absent", "damaged")
    payload = b"not json"
    bad = sign.PREFIX + envelope.b64u(payload) + "." + envelope.b64u(hmac.new(_gw1_key(), payload,
                                                                              hashlib.sha256).digest()[:20])
    with pytest.raises(sign.SignError) as e:
        sign.verify(V.LINK_PRIV, bad, V.NOW)
    assert e.value.why == "damaged"


@pytest.mark.parametrize("body", [{"act": "other", "pub": "x", "ts": V.NOW, "nonce": "ab" * 8},
                                  {"act": "claim", "ts": V.NOW, "nonce": "ab" * 8},
                                  {"act": "claim", "pub": "x", "ts": V.NOW},
                                  {"pub": "x", "ts": V.NOW, "nonce": "ab" * 8}])
def test_a_signed_body_without_act_claim_pub_or_nonce_is_incomplete(body):
    with pytest.raises(sign.SignError) as e:
        sign.verify(V.LINK_PRIV, _forge(body), V.NOW)
    assert e.value.why == "incomplete"
