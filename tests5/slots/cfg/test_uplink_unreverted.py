"""Аплинк после «Применить» на шлюзе не поднялся, и прежний не вернулся (`cfg_ack.unreverted` с `uplink`): сервер
говорит об этом администратору один раз на появление признака; расхождения обвязки аплинк не касается.

Цена ошибки: бот шлюза без аплинка молчит, и никто не узнаёт, что у шлюза нет выхода в интернет; повтор того же ответа
или ответ человека по другому разделу шлёт то же сообщение снова; невернувшийся аплинк держит без конца тревогу
«конфигурация неактуальна», хотя обвязка давно сошлась.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan.reasons import Reason

from ._make import Sess, bundle_of, first_doc, section_prints, settled
from awgbot.agent.wire.gwchan import doc

UP = Reason("uplink_down", n=60, d="DUMMY")
ENV = Reason("unit", d="DUMMY")
UNREV, DRIFT, CLEARED = "evt_gateway_uplink_unreverted", "evt_gateway_config_drift", "evt_gateway_config_drift_cleared"


def _settled(w, n=1):
    w.usable_slot(n)
    s = Sess(w, n)
    d = first_doc(s)
    settled(s, d, bundle=bundle_of(d), link_contract=doc.LINK_CONTRACT)
    return s, d


def _ack(s, d, **kw):
    s.ack(d, **kw)
    s.settle()


def _said(w, *kinds):
    return [e for e in w.events("slots").emitted if e.kind in kinds]


def test_the_unreverted_uplink_is_said_once(w):
    s, d = _settled(w)
    _ack(s, d, failed={"uplink": UP}, unreverted=["uplink"])
    [e] = _said(w, UNREV)
    assert e.fields["os"] == "DUMMY" and e.fields["slot"]["id"] == 1, e.fields
    _ack(s, d, failed={"uplink": UP}, unreverted=["uplink"])
    _ack(s, d, declined={"mail": section_prints(d).get("mail", "ab" * 8)})
    assert len(_said(w, UNREV)) == 1, "повтор ответа или ответ по другому разделу сказал снова"


def test_a_refused_uplink_without_the_mark_is_not_said(w):
    s, d = _settled(w)
    _ack(s, d, failed={"uplink": UP})
    assert _said(w, UNREV) == []


def test_the_unreverted_uplink_is_no_drift_item_and_does_not_hold_the_all_clear(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _ack(s, d, failed={"env": ENV})
    w.tick("slots.drift")
    s.delta(bundle=bundle_of(d))
    _ack(s, d, applied=["env"], failed={"uplink": UP}, unreverted=["uplink"])
    assert [i.kind for i in w.slots.drift(1).items] == []
    w.tick("slots.drift")
    assert [e.kind for e in _said(w, DRIFT, CLEARED)] == [DRIFT, CLEARED], "невернувшийся аплинк держит отбой"
