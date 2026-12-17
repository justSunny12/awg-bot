"""Самопроверка обвязки стенда `gw.keep`: образцы блоков — по форме `wire/gwchan/keep.py` и словарю канала, подставные
соседи помнят записанное.

Цена ошибки: образец `keep_back`, который словарь отбросил бы, — тесты возврата копии проверяют тишину, а не модуль;
соседи, не помнящие записанного, — «ничего не потеряно» сверяется с подставкой.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import keep, kinds
from tests5.kit import FakeClock

from ._make import MONTH, OWN_FW, OWN_SAVED, SRV_FW, Scene, back_body, items


def test_a_sample_back_word_passes_the_dictionary_of_the_gateway_side():
    it = items(OWN_FW)
    body = back_body(it, why="same", traffic=keep.Traffic(month=MONTH, rx=5, tx=6))
    assert body["why"] == "same" and body["hash"] == keep.print_(it)
    assert keep.clean(body["items"]) == it
    assert body["traffic"] == {"month": MONTH, "rx": 5, "tx": 6}


def test_the_own_and_the_server_samples_differ_in_every_group():
    assert set(OWN_FW) == set(SRV_FW) == set(keep.FW_KEYS)
    assert all(OWN_FW[k] != SRV_FW[k] for k in keep.FW_KEYS), (OWN_FW, SRV_FW)


def test_the_scene_month_merge_continues_only_the_same_month():
    s = Scene(FakeClock())
    assert s.gwhost.month_merge(month=MONTH, rx=10, tx=20) is True
    assert s.gwhost.link().month_rx == 1_010
    assert s.gwhost.month_merge(month="2000-01", rx=10, tx=20) is False


def test_the_scene_parses_blocks_of_both_paths():
    s = Scene(FakeClock())
    blk = keep.block(items(OWN_FW), at="2026-01-15T12:00:00+03:00")
    s.channel.send(kind="keep", body=kinds.build("keep", blk))
    s.channel.queue(kind="keep", body=kinds.build("keep", blk))
    assert [b["hash"] for b in s.blocks()] == [blk["hash"], blk["hash"]]


def test_the_scene_remembers_the_saved_access():
    s = Scene(FakeClock())
    assert s.gwssh.saved_put(saved=OWN_SAVED) is True and s.gwssh.saved() == OWN_SAVED
