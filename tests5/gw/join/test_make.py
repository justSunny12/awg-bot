"""Самопроверка обвязки стенда `gw.join`: токен собирается и разбирается договором провода, вторая сторона
сопряжения считает тот же код, что и формула `wire/sas` от стороны шлюза, ящик `join_ok` проходит строгую проверку.

Цена ошибки: стенд выдаёт код, который не сошёлся бы ни у какого шлюза, — тест «код у обеих сторон один» падает на
подставке; ящик стенда не по форме — тест принятия секретов проверяет отказ, а не приём.
"""
from __future__ import annotations

from awgbot.agent.wire import envelope, sas
from awgbot.agent.wire.gwchan import jointoken
from awgbot.agent.wire.gwchan.check import check_join_box
from tests5.kit import FakeClock

from ._make import (BOX, CHANNEL_PORT, GW_ADDR, JID, LINK_PORT, SLOT, Scene, ServerSide, claim_token, command, token)


def test_the_token_round_trips_and_the_command_holds_it():
    clock = FakeClock()
    tok = jointoken.decode(token(clock))
    assert (tok.join_id, tok.slot, tok.channel_port, tok.link_port, tok.gw_addr) == (JID, SLOT, CHANNEL_PORT,
                                                                                     LINK_PORT, GW_ADDR)
    assert jointoken.find(command(clock)) == token(clock)


def test_the_server_side_code_is_the_code_of_the_gateway_side():
    gw_priv, gw_pub = sas.new_pair()
    srv = ServerSide({"eph": envelope.b64u(gw_pub)})
    k = sas.shared(gw_priv, srv.pub)
    assert sas.code(JID, SLOT, gw_pub, srv.pub, k) == srv.code
    assert sas.pair_key(JID, k) == srv.kp


def test_the_sample_box_passes_the_strict_check():
    check_join_box(dict(BOX))


def test_the_claim_token_has_the_wire_form():
    assert claim_token(FakeClock()).startswith("GW1:")


def test_said_reads_words_of_both_paths():
    scene = Scene(FakeClock())
    scene.channel.send("join_done", {"id": JID})
    scene.channel.queue("installed", {})
    assert scene.said("join_done") == [{"id": JID}] and scene.said("installed") == [{}]
