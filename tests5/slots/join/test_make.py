"""Самопроверка дополнений стенда порций S6/S7 (`_make.py`) без тела модуля: шлюзовая сторона заявки проходит белый
список конфига линка и выводит ключ канала, токен с её ключами собирается и разбирается проводом, код
подтверждения сходится на двух концах, новая сессия шлюза — новый нонс, без транспорта тест сессии падает явно.

Цена ошибки: стенд отдаёт слотам шлюзовую сторону, которую служба хоста не отдала бы (ключ вне белого списка), —
тело проверяется на невозможном входе; подставной шлюз считает код не так, как провод, — тест «код совпал» ложен;
повтор нонса в новой сессии — сервер справедливо её отвергает, а тест винит тело.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.wire import envelope, sas
from awgbot.agent.wire.gwchan import jointoken, kinds
from awgbot.agent.wire.token import Obf
from awgbot.core.link.model import conf_check
from tests5.kit import FakeClock

from ._make import I1_LINE, OBF, SAME_BOT_TOKEN, TOKEN, JoinGw, dial, fresh

CIDR, PORT = "10.99.99.4/30", 8443


def test_the_join_side_passes_the_link_allow_list():
    gw = JoinGw(2, FakeClock(), i1=I1_LINE)
    conf = gw.side_conf(CIDR, PORT)
    conf_check(conf)
    assert {line.key for line in conf.lines} >= {k for k, _ in OBF} | {"I1", "PrivateKey"}


def test_without_i1_the_side_has_none():
    conf = JoinGw(2, FakeClock()).side_conf(CIDR, PORT)
    assert "I1" not in {line.key for line in conf.lines}


def test_the_channel_key_comes_from_the_token_private_key():
    gw = JoinGw(1, FakeClock())
    tok = jointoken.JoinToken(slot=1, version="4.9.0", join_id="0123456789abcdef", expires=1_800_000_000,
                              host="203.0.113.10", link_port=443, channel_port=8787, gw_addr="10.99.99.2",
                              vps_pub=b"\x20" * 32, gw_priv=gw.priv_bytes(),
                              obf=Obf(jc=4, jmin=40, jmax=70, s=(15, 25, 35, 45),
                                      h=((100, 200), (300, 400), (500, 600), (700, 800))))
    back = jointoken.decode(jointoken.encode(tok))
    assert envelope.channel_key(base64.b64encode(back.gw_priv).decode()) == gw.key


def test_both_ends_compute_one_code():
    gw = JoinGw(1, FakeClock())
    srv_priv, srv_pub = sas.new_pair()
    join_id = "0123456789abcdef"
    mine = gw.sas_code(envelope.b64u(srv_pub), join_id, 1)
    theirs = sas.code(join_id, 1, gw.eph_pub, srv_pub, sas.shared(srv_priv, gw.eph_pub))
    assert mine == theirs


def test_the_join_hello_is_a_first_word_with_join_fields():
    gw = fresh(JoinGw(1, FakeClock()))
    raw = envelope.unpack(gw.key, gw.join_hello("0123456789abcdef"))
    assert kinds.first("gateway", raw) is not None
    body = kinds.parse("gateway", raw).body
    assert body["join"] == "0123456789abcdef" and body["eph"] and body["host"]


def test_a_fresh_session_has_a_fresh_nonce():
    gw = JoinGw(1, FakeClock())
    a = fresh(gw).nonce
    b = fresh(gw).nonce
    assert a != b and len(a) == len(b) == envelope.NONCE_BYTES
    assert (gw.seq, gw.first, gw.last_in) == (-1, None, None)


def test_without_a_transport_a_session_fails_plainly():
    class Bare:
        pass
    with pytest.raises(pytest.fail.Exception):
        dial(Bare(), local="10.99.99.1", peer="10.99.99.2")


def test_the_same_bot_token_names_the_same_bot():
    assert SAME_BOT_TOKEN.split(":")[0] == TOKEN.split(":")[0] and SAME_BOT_TOKEN != TOKEN
    assert len(SAME_BOT_TOKEN) == len(TOKEN)
