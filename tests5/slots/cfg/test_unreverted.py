"""Шлюз не применил раздел и не вернул прежнее (`cfg_ack.unreverted`): сервер хранит признак в ответе шлюза,
показывает его в `Cfg.failed` и говорит администратору расхождением (`link_unreverted` вместо `contract`,
`env_unreverted` — сам по себе).

Цена ошибки: администратор узнаёт о невернувшемся конфиге линка только из журнала шлюза; ответ человека по другому
разделу стирает признак; при невернувшихся строках обвязки, которые совпали с выданными, расхождение молчит — или
вовсе шлёт отбой «конфигурация актуализирована», хотя шлюз отказал.
"""
from __future__ import annotations

from awgbot.agent.slots.cfg import doc as cfg_doc
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.reasons import Reason

from ._make import Sess, bundle_of, first_doc, section_prints, settled

WHY = Reason("link_down", d="DUMMY")
DRIFT, CLEARED = "evt_gateway_config_drift", "evt_gateway_config_drift_cleared"


def _settled(w, n=1):
    w.usable_slot(n)
    s = Sess(w, n)
    d = first_doc(s)
    settled(s, d, bundle=bundle_of(d), link_contract=doc.LINK_CONTRACT)
    return s, d


def _ack(s, d, **kw):
    s.ack(d, **kw)
    s.settle()


def _marks(w):
    return {f.section: f.unreverted for f in w.slots.cfg(1).failed}


def _kinds(w):
    return [i.kind for i in w.slots.drift(1).items]


def _said(w):
    return [(e.kind, [i["kind"] for i in e.fields.get("items", [])]) for e in w.events("slots").emitted
            if e.kind in (DRIFT, CLEARED)]


# ── запись и чтение ──────────────────────────────────────────────────────────

def test_the_mark_is_kept_and_read_per_refused_section(w):
    s, d = _settled(w)
    _ack(s, d, failed={"env": WHY, "link": WHY}, unreverted=["link"])
    assert _marks(w) == {"env": False, "link": True}


def test_an_answer_on_another_section_keeps_the_mark(w):
    s, d = _settled(w)
    _ack(s, d, failed={"env": WHY, "link": WHY}, unreverted=["env", "link"])
    _ack(s, d, declined={"uplink": section_prints(d)["uplink"]})
    assert _marks(w) == {"env": True, "link": True}, "ответ человека по другому разделу стёр признак"


def test_a_new_answer_on_the_section_decides_the_mark(w):
    s, d = _settled(w)
    _ack(s, d, failed={"env": WHY, "link": WHY}, unreverted=["env", "link"])
    _ack(s, d, failed={"link": WHY})
    assert _marks(w) == {"env": True, "link": False}


def test_a_section_out_of_the_refusal_loses_the_mark(w):
    s, d = _settled(w)
    _ack(s, d, failed={"env": WHY, "link": WHY}, unreverted=["link"])
    _ack(s, d, applied=["link"])
    assert _marks(w) == {"env": False}


def test_an_answer_moved_onto_a_new_document_forgets_the_mark_with_the_refusal():
    was = {"gen": 2, "hash": "ab" * 8, "applied": [], "wait": {}, "declined": {}, "failed": {"link": {"c": "unit"}},
           "unreverted": ["link"], "retry": False}
    got = cfg_doc.followed(was, "cd" * 8, 3)
    assert got is not None and (got["failed"], got["unreverted"]) == ({}, [])


# ── расхождение ──────────────────────────────────────────────────────────────

def test_an_unreverted_link_is_its_own_item_and_is_said(w):
    s, d = _settled(w)
    _ack(s, d, failed={"link": WHY}, unreverted=["link"])
    assert _kinds(w) == ["link_unreverted"]
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["link_unreverted"])]


def test_an_unreverted_unit_is_said_even_when_its_lines_match(w):
    """Строки обвязки совпали с выданными (элементов `env` нет), а шлюз не применил и не вернул прежнее — элемент
    сам по себе, одно событие, отбоя нет, пока признак стоит."""
    s, d = _settled(w)
    _ack(s, d, failed={"env": WHY}, unreverted=["env"])
    assert _kinds(w) == ["env_unreverted"]
    w.tick("slots.drift")
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env_unreverted"])]


def test_a_told_drift_is_not_cleared_while_the_unit_stays_unreverted(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _ack(s, d, failed={"env": WHY})
    w.tick("slots.drift")
    s.delta(bundle=bundle_of(d))
    _ack(s, d, failed={"env": WHY}, unreverted=["env"])
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env"]), (DRIFT, ["env_unreverted"])], "при отказе шлюза ушёл отбой"


def test_the_mark_makes_a_new_set(w):
    s, d = _settled(w)
    _ack(s, d, failed={"link": WHY})
    w.tick("slots.drift")
    _ack(s, d, failed={"link": WHY}, unreverted=["link"])
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["contract"]), (DRIFT, ["link_unreverted"])]
