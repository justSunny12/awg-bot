"""Документ и слот чужой линии («голая карточка»): документ ему не собирается и
не уходит — ни действием, ни тактом (`slots.deliver`, `slots.drift`),
`configs.of_gateway` его устройства не зовётся; чтения `cfg` и `drift` отвечают последним известным, без отказа.

Цена ошибки: сервер собирает и шлёт документ шлюзу, который его не поймёт, и при каждом такте дёргает
конфиги; карточка шлюза чужой линии падает на чтении документа вместо «требует обновления».
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import doc

from .._make import TOKEN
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


def test_channel_touch_skips_the_slot_of_another_line(w):
    device = _card(w)
    w.slots.channel_touch(2)
    w.slots.channel_touch()
    assert _built_for(w, device) == []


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


def test_a_token_for_the_card_waits_and_goes_with_the_line(w):
    """Токен для слота чужой линии записывается и уходит, когда шлюз придёт с линией сервера: первое `hello`
    линии сервера снимает состояние, и документ несёт токен."""
    _card(w)
    with w.admin_acts():
        assert w.slots.bot_put(2, TOKEN, None).online is False, "шлюз чужой линии назван «на связи»"
    assert w.slots.get(2).usable is False
    s = Sess(w, 2)
    assert w.slots.get(2).usable is True
    d = first_doc(s)
    assert d.bot == doc.BotSec(p="telegram", token=TOKEN), "токен, введённый для карточки, потерян"
