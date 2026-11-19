"""Самопроверка обвязки стенда `gw.keep`: образцы блоков — по форме `wire/gwchan/keep.py` и словарю канала, подставные
соседи помнят записанное.

Цена ошибки: образец `keep_back`, который словарь отбросил бы, — тесты возврата копии проверяют тишину, а не модуль;
соседи, не помнящие записанного, — «ничего не потеряно» сверяется с подставкой.
"""
from __future__ import annotations

import json

from awgbot.agent.settings.model import Kept
from awgbot.agent.wire.gwchan import keep, kinds
from tests5.kit import FakeClock

from ._make import (MAIL_PASSWORD, MONTH, OWN_CONF, OWN_SAVED, Scene, back_body, draft, items, mail_items)


def test_a_sample_back_word_passes_the_dictionary_of_the_gateway_side():
    it = items(OWN_CONF, {"SSH_FILTER": "1"}, mail_items(draft(), "0123456789abcdef"))
    body = back_body(it, why="same", traffic=keep.Traffic(month=MONTH, rx=5, tx=6))
    assert body["why"] == "same" and body["hash"] == keep.print_(it)
    assert keep.clean(body["items"]) == it
    assert body["traffic"] == {"month": MONTH, "rx": 5, "tx": 6}


def test_the_mail_of_a_sample_keeps_its_memo_and_password():
    it = items(mail=mail_items(draft(), "0123456789abcdef"))
    assert it.mail is not None and it.mail["keep"] == "0123456789abcdef" and it.mail["password"] == MAIL_PASSWORD


def test_settings_of_the_scene_are_json_words_and_kept_put_writes_them():
    s = Scene(FakeClock())
    s.settings.kept_put(items=[Kept(key="app.gateway.temp_alert_c", value=json.dumps(80))])
    assert s.conf == {"app.gateway.temp_alert_c": 80}
    assert s.settings.kept() == [Kept(key="app.gateway.temp_alert_c", value="80")]


def test_the_scene_month_merge_continues_only_the_same_month():
    s = Scene(FakeClock())
    assert s.gwhost.month_merge(month=MONTH, rx=10, tx=20) is True
    assert s.gwhost.link().month_rx == 1_010
    assert s.gwhost.month_merge(month="2000-01", rx=10, tx=20) is False


def test_the_scene_parses_blocks_of_both_paths():
    s = Scene(FakeClock())
    blk = keep.block(items(OWN_CONF), at="2026-01-15T12:00:00+03:00")
    s.channel.send(kind="keep", body=kinds.build("keep", blk))
    s.channel.queue(kind="keep", body=kinds.build("keep", blk))
    assert [b["hash"] for b in s.blocks()] == [blk["hash"], blk["hash"]]


def test_the_scene_remembers_saved_access_mail_and_memo():
    s = Scene(FakeClock())
    assert s.gwssh.saved_put(saved=OWN_SAVED) is True and s.gwssh.saved() == OWN_SAVED
    s.mail.put(draft=draft())
    s.cfg.declined_put(section="mail", server_print="0123456789abcdef")
    assert s.mail.secret() == draft() and s.cfg.declined(section="mail") == "0123456789abcdef"
