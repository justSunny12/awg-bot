"""Документ и слот чужой линии («голая карточка», `slots.md` II.12, II.9; правило 47): документ ему не собирается и
не уходит — ни действием, ни тактом (`slots.deliver`, `slots.drift`), разделы резерва для него не спрашиваются,
`configs.of_gateway` его устройства не зовётся; чтения `cfg` и `drift` отвечают последним известным, без отказа.

Цена ошибки: сервер собирает и шлёт документ шлюзу, который его не поймёт, и при каждом такте дёргает резерв и
конфиги; карточка шлюза чужой линии падает на чтении документа вместо «требует обновления».
"""
from __future__ import annotations

from ._make import Sess, first_doc


def _card(w):
    w.usable_slot(1)
    w.transfer_slot(2)
    w.trail.clear()
    return w.device_of(2)


def _built_for(w, device):
    return [c for c in w.low.configs.calls_of("of_gateway") if c["device"] == device]


def test_ticks_do_not_build_the_document_of_another_line(w):
    device = _card(w)
    w.tick("slots.deliver")
    w.tick("slots.drift")
    assert _built_for(w, device) == [], "документ собирался шлюзу другой линии"
    assert 2 not in [a["slot"] for a in w.trail.of("sections.of")]


def test_channel_touch_skips_the_slot_of_another_line(w):
    device = _card(w)
    w.slots.channel_touch(2)
    w.slots.channel_touch()
    assert _built_for(w, device) == []
    assert 2 not in [a["slot"] for a in w.trail.of("sections.of")]


def test_cfg_and_drift_of_the_card_read_without_refusal(w):
    _card(w)
    c = w.slots.cfg(2)
    assert (c.slot, c.due) == (2, []), "карточке другой линии назначен документ к доставке"
    dr = w.slots.drift(2)
    assert (dr.slot, dr.items) == (2, [])


def test_the_drift_tick_says_nothing_about_the_card(w):
    _card(w)
    w.tick("slots.drift")
    assert w.events("slots").of("evt_gateway_config_drift") == []


def test_a_bot_decision_for_the_card_waits_and_goes_with_the_line(w):
    """Решение для слота чужой линии записывается и уходит, когда шлюз придёт с линией сервера: первое `hello`
    линии сервера снимает состояние, и документ несёт решение «без бота»."""
    _card(w)
    with w.admin_acts():
        w.slots.bot_off(2)
    assert w.slots.get(2).usable is False
    s = Sess(w, 2)
    assert w.slots.get(2).usable is True
    d = first_doc(s)
    assert d.bot is not None and d.bot.p == "", "решение, принятое для карточки, потеряно"
