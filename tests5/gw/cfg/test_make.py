"""Самопроверка обвязки стенда `gw.cfg`: образцы документов проходят проверку шлюза, подставные соседи отвечают по
договорам и ведут стоящее.

Цена ошибки: образец документа, который шлюз отверг бы проверкой, — все тесты применения видят отказ документа
целиком и проверяют подставку, а не модуль; соседи, не помнящие записанного, — «молча или вопрос» сверяется с тем, чего
на шлюзе не было.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan import doc, kinds, prints
from awgbot.agent.wire.gwchan.check import CfgRefused
from tests5.kit import FakeClock

from ._make import (ADMIN, DEV_PUB, ENV, MOVED_UPLINK, STANDING_UPLINK, TOKEN, TWIN_PUB, Scene, body_of, checked,
                    document, draft_of, link_conf, mail, quorum_sec, reserve_sec, uplink)


def _full() -> doc.Doc:
    return document(server=doc.ServerSec(name="srv-one"), link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821")),
                    mail=mail(), admin=ADMIN, bot=doc.BotSec(p="telegram", token=TOKEN), uplink=MOVED_UPLINK,
                    reserve=reserve_sec(), quorum=quorum_sec())


def test_a_full_sample_document_passes_the_gateway_check():
    got = checked(_full())
    assert got.gen == 7 and got.server is not None and got.uplink is not None and got.quorum is not None


@pytest.mark.parametrize("up", [STANDING_UPLINK, MOVED_UPLINK, uplink(prev=uplink(twin=True).pubkey),
                                uplink(twin=True)])
def test_every_sample_uplink_passes_the_check(up):
    assert checked(document(uplink=up)).uplink is not None


def test_the_twin_uplink_names_this_device_as_the_previous_key():
    twin = uplink(twin=True)
    assert twin.pubkey == TWIN_PUB and twin.prev_pubkey == DEV_PUB != TWIN_PUB


def test_the_hash_of_a_sample_is_the_print_of_its_sections_and_differs_by_value():
    a, b = document(mail=mail()), document(mail=mail(login="other@example.org"))
    assert a.hash and a.hash != b.hash
    assert prints.mail_print(a.mail) != prints.mail_print(b.mail)


def test_the_body_passes_the_dictionary_of_the_server_side():
    body = body_of(_full())
    assert body["gen"] == 7 and set(doc.SECTIONS) <= set(body)


def test_a_sample_with_a_bad_env_value_is_refused_by_the_check():
    with pytest.raises(CfgRefused) as e:
        checked(document(env={**ENV, "LAN_MODE": "2"}))
    assert e.value.code == "lan_mode"


def test_the_scene_remembers_what_its_actions_wrote():
    s = Scene(FakeClock())
    s.gwhost.apply(env={**ENV, "ADMIN_IPS": "10.8.0.3"}, link=doc.LinkConf(conf=link_conf("x.example.org:1")))
    assert s.gwhost.env().admin_ips == ("10.8.0.3",) and "x.example.org" in s.gwhost.link_conf().conf
    s.mail.put(draft=draft_of(mail()))
    assert s.mail.secret().login == "box@example.org"
    s.gwhost.uplink_put(up=MOVED_UPLINK)
    assert s.gwhost.uplink_conf() == MOVED_UPLINK
    s.reserve.section_put(section=reserve_sec())
    assert s.reserve.prints()[0] == prints.reserve_print(reserve_sec())
    assert s.writes() == ["gwhost.apply", "mail.put", "gwhost.uplink_put", "reserve.section_put"]


def test_the_scene_parses_queued_acks_with_the_wire_functions():
    s = Scene(FakeClock())
    ack = doc.Ack(gen=3, hash="0123456789abcdef", applied=("env",), wait={"uplink": "fedcba9876543210"}, declined={},
                  failed={})
    s.channel.queue(kind="cfg_ack", body=kinds.build("cfg_ack", doc.ack_build(ack)))
    assert s.acks() == [ack]


def test_the_admin_of_the_scene_keeps_the_terminal_binding_and_follows_admin_put():
    s = Scene(FakeClock())
    from awgbot.agent.identity.model import BindingRef
    s.identity.admin_put(bindings=[BindingRef(provider="telegram", subject="100000002", label="", handle="")])
    got = s.identity.admin()
    assert [(b.provider, b.subject) for b in got.bindings] == [("cli", "root"), ("telegram", "100000002")]


def test_the_loose_neighbours_take_the_env_and_quorum_maps_the_codec_does_not():
    """`gw.host.apply(env)` и `gw.reserve.quorum_put(section)` несут словарь с ключом-литералом: подставной сосед
    обязан принять их по подписи, а вызов не по подписи — отвергнуть."""
    s = Scene(FakeClock())
    s.reserve.quorum_put(section=quorum_sec())
    assert s.reserve.prints()[1] == prints.quorum_print(quorum_sec())
    with pytest.raises(AssertionError):
        s.gwhost.apply(env=ENV, link=None, extra=1)
