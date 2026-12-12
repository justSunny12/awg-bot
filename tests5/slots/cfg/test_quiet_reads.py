"""Покой документа: снимок — коммит «счётчики» (верхние такты не будятся) и без новостей, и с ними; данные —
только смена подстановки адреса сервера и событие о ждущих уведомлениях; сверка доставки читает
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


def _quiet(w):
    w.usable_slot(1)
    s = Sess(w, 1)
    settled(s, first_doc(s))
    got: list = []
    w.kernel.on_commit(got.append)
    w.clock.shift(seconds=30)
    return s, got


def _kinds(got):
    return [(c.kind, sorted(c.owners)) for c in got]


def test_a_snapshot_without_news_is_a_counters_commit(w):
    s, got = _quiet(w)
    s.delta()
    s.settle()
    assert _slots(got) and set(_slots(got)) == {COUNTERS}, _kinds(got)


@pytest.mark.parametrize("fields", [{"egress_ok": False}, {"lan_addr": "192.168.1.77"}, {"boot_id": "DUMMY-boot-2"},
                                    {"adapters": []}],
                         ids=["egress", "lan_addr", "boot", "adapters"])
def test_news_of_the_snapshot_wake_no_upper_tick(w, fields):
    """Новость в снимке — его поля читает только приём (документ, соседи, верхние модули канала прямым вызовом):
    коммит «счётчики», без «данных» у `slots` и без коммита без владельцев — такты-подписчики не будятся."""
    s, got = _quiet(w)
    s.delta(**fields)
    s.settle()
    assert _slots(got) and DATA not in _slots(got), _kinds(got)
    assert not [c for c in got if not c.owners], _kinds(got)


def test_a_grown_count_of_unread_notices_wakes_nothing(w):
    s, got = _quiet(w)
    s.delta(attn=3)                                       # 0 → n: событие о ждущих — данные (очередь событий)
    s.settle()
    got.clear()
    s.delta(attn=5)                                       # n → m: ни события, ни данных
    s.settle()
    assert _slots(got) and DATA not in _slots(got), _kinds(got)


def test_a_new_proved_server_address_is_data(w):
    """Смена подстановки адреса сервера — новость по делу: документ слота меняет Endpoint (данные дают и ключ подстановки,
    и пересборка документа; что ключ подстановки — данные, сторожит перечень реестра)."""
    s, got = _quiet(w)
    s.delta(srv_ep="198.51.100.20")
    s.settle()
    assert DATA in _slots(got), _kinds(got)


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
