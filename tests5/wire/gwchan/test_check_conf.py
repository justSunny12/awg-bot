"""Проверка конфигов документа (`gwchan/check_conf.py`): линк, аплинк, смена ключей, разделы резерва, документ.

Цена ошибки: конфиг линка с чужим адресом или вторым `[Peer]`, пропущенный сервером, — шлюз отвергает документ
(или, хуже, применяет и теряет линк); ключи линка, сменённые документом мимо смены ключей, — канал глохнет;
смена ключей с несходящейся парой — линк на новых ключах не поднимается; документ без `env` — шлюз применяет
разделы без своей обвязки.
"""
from __future__ import annotations

import base64
import dataclasses

import pytest

from awgbot.agent.wire import keys
from awgbot.agent.wire.gwchan import check, check_conf as cc, doc
from tests5.wire import _vectors as V
from tests5.wire.gwchan import _make as M

PEER_PUB = M.WG_PUB
LINK = ("# awg-bot: контракт линка 1\n[Interface]\nPrivateKey = " + V.LINK_PRIV + "\nAddress = 10.99.0.2/30\n\n"
        "[Peer]\nPublicKey = " + PEER_PUB + "\nAllowedIPs = 10.99.0.1/32\nEndpoint = 203.0.113.7:51820\n"
        "PersistentKeepalive = 25\n")
CIDR = "10.99.0.0/30"


def _link(text=LINK):
    return doc.LinkConf(conf=text)


def test_good_link_passes():
    p = cc.check_link(_link(), M.ENV, link_cidr=CIDR)
    assert p.get("Interface", "Address") == "10.99.0.2/30" and p.stamp == "1"


def test_link_with_two_peers_is_refused():
    text = LINK + "\n[Peer]\nPublicKey = " + PEER_PUB + "\nAllowedIPs = 10.99.0.5/32\n"
    with pytest.raises(check.CfgRefused):
        cc.check_link(_link(text), M.ENV, link_cidr=CIDR)


def test_link_address_outside_the_link_net_is_refused():
    with pytest.raises(check.CfgRefused) as e:
        cc.check_link(_link(LINK.replace("10.99.0.2/30", "10.99.0.6/30")), M.ENV, link_cidr=CIDR)
    assert e.value.code == "link_not_in_cidr"


def test_link_address_changed_against_the_standing_one_is_refused():
    with pytest.raises(check.CfgRefused) as e:
        cc.check_link(_link(), M.ENV, link_cidr=CIDR, address="10.99.0.1/30")
    assert e.value.code == "link_address_changed"


def test_link_keys_fixed_outside_a_rekey():
    other = keys.pubkey_of(V.LINK_PRIV)
    with pytest.raises(check.CfgRefused) as e:
        cc.check_link(_link(), M.ENV, link_cidr=CIDR, fixed={"PublicKey": other})
    assert e.value.code == "link_keys_fixed"


def test_link_comments_other_than_the_stamp_are_refused():
    with pytest.raises(check.CfgRefused):
        cc.check_link(_link(LINK.replace("[Peer]", "# note\n[Peer]")), M.ENV, link_cidr=CIDR)


def test_link_allowed_ips_rule_of_the_side_is_applied():
    seen = []

    def rule(entries):
        seen.append(tuple(entries))
        return "link_allowed_ips"
    with pytest.raises(check.CfgRefused) as e:
        cc.check_link(_link(), M.ENV, link_cidr=CIDR, allowed=rule)
    assert e.value.code == "link_allowed_ips" and seen, "правило стороны не позвано"


def test_link_key_outside_the_allow_list_is_refused():
    with pytest.raises(check.CfgRefused):
        cc.check_link(_link(LINK.replace("PersistentKeepalive = 25\n", "PostUp = rm -rf /\n")), M.ENV, link_cidr=CIDR)


def test_uplink_needs_table_off_and_keys_of_the_form():
    conf = ("[Interface]\nPrivateKey = " + V.LINK_PRIV + "\nAddress = 10.8.0.9/32\nTable = off\n\n[Peer]\nPublicKey = "
            + PEER_PUB + "\nAllowedIPs = 0.0.0.0/0\nEndpoint = 203.0.113.7:51820\n")
    up = doc.UplinkConf(conf=conf, pubkey=keys.pubkey_of(V.LINK_PRIV), prev_pubkey="")
    assert cc.check_uplink(up).get("Interface", "Table").lower() == "off"
    with pytest.raises(check.CfgRefused):
        cc.check_uplink(dataclasses.replace(up, conf=conf.replace("Table = off\n", "")))
    with pytest.raises(check.CfgRefused):
        cc.check_uplink(dataclasses.replace(up, pubkey="not-a-key"))
    with pytest.raises(check.CfgRefused) as e:
        cc.check_uplink(dataclasses.replace(up, pubkey=PEER_PUB))
    assert e.value.code == "uplink_key", "конфиг другого устройства принят аплинком шлюза"


def test_rekey_needs_the_same_address_and_matching_keys():
    new_priv = base64.b64encode(b"\x04" * 32).decode()   # любой base64 от 32 байт годится закрытым ключом
    new_peer = base64.b64encode(b"\x03" * 32).decode()
    new = LINK.replace(V.LINK_PRIV, new_priv).replace(PEER_PUB, new_peer)
    assert cc.check_link_rekey(new, LINK).get("Interface", "PrivateKey") == new_priv
    with pytest.raises(check.CfgRefused):
        cc.check_link_rekey(new.replace("10.99.0.2/30", "10.99.0.6/30"), LINK)
    # смена ключей меняет оба ключа: тот же свой или тот же ключ сервера — менять нечего
    for same in (LINK.replace(V.LINK_PRIV, new_priv), LINK.replace(PEER_PUB, new_peer)):
        with pytest.raises(check.CfgRefused) as e:
            cc.check_link_rekey(same, LINK)
        assert e.value.code == "rekey_conf"


def test_quorum_section():
    sec = M.full_doc().quorum
    raw = doc.build(dataclasses.replace(M.full_doc()))["quorum"]
    assert cc.check_quorum(raw) == sec
    for bad in ({**raw, "l": "c"}, {**raw, "members": [f"a{i}" for i in range(1, 70)]},
                {**raw, "point": {**raw["point"], "x": 1}}, {**raw, "point": {**raw["point"], "x": 255}}, "x"):
        with pytest.raises(check.CfgRefused):
            cc.check_quorum(bad)


def test_reserve_section():
    raw = doc.build(M.full_doc())["reserve"]
    assert cc.check_reserve(raw) == M.full_doc().reserve
    with pytest.raises(check.CfgRefused):
        cc.check_reserve("x")


def test_doc_needs_env_and_passes_the_rest():
    d = M.full_doc()
    got = cc.check_doc(dataclasses.replace(d, link=None, uplink=None, reserve=None, quorum=None), link_cidr=CIDR)
    assert got.env is not None
    with pytest.raises(check.CfgRefused) as e:
        cc.check_doc(dataclasses.replace(d, env=None), link_cidr=CIDR)
    assert e.value.section == "env"


def test_doc_with_one_bad_section_is_refused_whole():
    d = dataclasses.replace(M.full_doc(), link=None, uplink=None, reserve=None, quorum=None,
                            server=doc.ServerSec(name="bad name!"))
    with pytest.raises(check.CfgRefused) as e:
        cc.check_doc(d, link_cidr=CIDR)
    assert e.value.section == "server"
