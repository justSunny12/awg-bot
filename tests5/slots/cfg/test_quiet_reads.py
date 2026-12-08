"""Покой документа: снимок без новостей — коммит «счётчики» (верхние такты не будятся), сверка доставки читает
шлюзовую сторону линка (секрет у службы хоста) раз на живой слот за ход; так же — действия, сменившие вход документа.

Цена ошибки: каждая дельта снимка будит такты обновлений, копий, маршрутизации и файервола; секрет линка читается
дважды за ход на каждый слот на связи.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.db import COUNTERS, DATA
from awgbot.agent.slots import _tails
from awgbot.agent.slots.bot import part as bot_part
from awgbot.agent.slots.join import _close as join_close
from awgbot.agent.slots.lanmap import acts as lan_acts
from awgbot.agent.slots.model import SlotId

from ._make import Sess, first_doc, settled


def _slots(got):
    return [c.kind for c in got if "slots" in c.owners]


def test_a_snapshot_without_news_is_a_counters_commit_and_news_are_data(w):
    w.usable_slot(1)
    s = Sess(w, 1)
    settled(s, first_doc(s))
    got: list = []
    w.kernel.on_commit(got.append)
    w.clock.shift(seconds=30)
    s.delta()
    s.settle()
    assert _slots(got) and set(_slots(got)) == {COUNTERS}, [(c.kind, sorted(c.owners)) for c in got]
    got.clear()
    s.delta(egress_ok=False)
    s.settle()
    assert DATA in _slots(got), [(c.kind, sorted(c.owners)) for c in got]


def test_the_delivery_tick_reads_the_link_side_once_per_live_slot(w):
    w.usable_slot(1)
    s = Sess(w, 1)
    settled(s, first_doc(s))
    w.trail.clear()
    w.tick("slots.deliver")
    reads = [a for a in w.trail.of("link.slot_side") if a.get("stage", "live") == "live"]
    assert len(reads) == 1, f"сторона линка прочитана {len(reads)} раз за ход"


def _touch_api_slot(w):
    w.slots.channel_touch(1)


def _touch_api_all(w):
    w.slots.channel_touch()


def _touch_tails(w):
    _tails._document(_ctx(w), SlotId(1))


def _touch_bot(w):
    bot_part._touch(_ctx(w), SlotId(1))


def _touch_join(w):
    join_close.touch(_ctx(w), SlotId(1), role=False)


def _touch_lan(w):
    lan_acts._documents(_ctx(w))


def _touch_device(w):
    w.built.api._document(SlotId(1))


def _ctx(w):
    return w.built.api._ctx


@pytest.mark.parametrize("touch", [_touch_api_slot, _touch_api_all, _touch_tails, _touch_bot, _touch_join, _touch_lan,
                                   _touch_device])
def test_a_changed_input_of_the_document_reads_the_link_side_once_per_live_slot(w, touch):
    w.usable_slot(1)
    s = Sess(w, 1)
    settled(s, first_doc(s))
    w.trail.clear()
    touch(w)
    reads = [a for a in w.trail.of("link.slot_side") if a.get("stage", "live") == "live"]
    assert len(reads) == 1, f"сторона линка прочитана {len(reads)} раз за ход"
