"""Самопроверка обвязки стенда `gw.rekey`: образцы конфигов проходят проверку провода, подставная обвязка ставит и
отказывает так, как обещает договор `gw.host`, слова собираются словарём.

Цена ошибки: «новые ключи» стенда отвергает сама проверка провода — тесты отказов проверяют образец, а не модуль;
подставная обвязка «ставит» конфиг при отказе — тесты возврата зелёные на сломанном модуле.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan.check import CfgRefused
from awgbot.agent.wire.gwchan.check_conf import check_link_rekey
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock

from ._make import (FP_NEW, K_NEW, NEW, NEW2, RID, STANDING, Scene, conf, keys_of, next_word, sealed_box, wg)


def test_the_sample_new_keys_pass_the_wire_check_against_the_standing_config():
    check_link_rekey(NEW, STANDING)
    check_link_rekey(NEW2, STANDING)


@pytest.mark.parametrize("text", [STANDING, conf(K_NEW, keys_of(STANDING).srv, wg(0x23)),
                                  conf(K_NEW, keys_of(NEW).srv, wg(0x23), addr="10.99.1.2/30")])
def test_the_samples_of_bad_keys_are_refused_by_the_wire_check(text):
    with pytest.raises(CfgRefused):
        check_link_rekey(text, STANDING)


def test_link_next_passes_the_dictionary_both_ways():
    assert next_word()["fp"] == FP_NEW and next_word()["id"] == RID and "conf" in next_word()
    joined = next_word(auto="join", box=sealed_box())
    assert joined["auto"] == "join" and "box" in joined and "conf" not in joined


def test_the_fake_link_switch_puts_or_refuses_by_the_outcome():
    scene = Scene(FakeClock())
    scene.outcomes = ["busy", "failed"]
    with pytest.raises(ApiError) as e:
        scene.gwhost.link_switch(LinkConf(conf=NEW), False)
    assert (e.value.name, e.value.data) == ("busy", {"why": "applying"})
    assert scene.gwhost.link_switch(LinkConf(conf=NEW), False).state == "failed" and scene.live == STANDING
    assert scene.gwhost.link_switch(LinkConf(conf=NEW), True).state == "ok" and scene.live == NEW
    assert scene.gwhost.link_conf() == LinkConf(conf=NEW) and scene.switches[-1] == (NEW, True)


def test_the_fake_link_reads_unknown_apart_from_dead():
    scene = Scene(FakeClock())
    scene.alive = False
    assert scene.gwhost.link().handshake == "stale" and scene.gwhost.link().alive is False
    scene.unknown = True
    assert scene.gwhost.link().handshake == "unknown"


def test_said_reads_words_of_both_paths():
    scene = Scene(FakeClock())
    scene.channel.send("link_ack", {"id": RID, "state": "ready"})
    scene.channel.queue("link_done", {"id": RID, "ok": True, "keys": "new"})
    assert scene.acks() == [(RID, "ready", "")]
    assert scene.said("link_done") == [{"id": RID, "ok": True, "keys": "new"}]
