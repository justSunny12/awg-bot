"""Шлюз не применил раздел и не вернул прежнее (`cfg_ack.unreverted`): сервер хранит признак в ответе шлюза,
показывает его в `Cfg.failed` и говорит администратору расхождением (`link_unreverted` вместо `contract`,
`env_unreverted` — сам по себе).

Цена ошибки: администратор узнаёт о невернувшемся конфиге линка только из журнала шлюза; ответ человека по другому
разделу стирает признак; при невернувшихся строках обвязки, которые совпали с выданными, расхождение молчит — или
вовсе шлёт отбой «конфигурация актуализирована», хотя шлюз отказал.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots.cfg import doc as cfg_doc
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.reasons import Reason

from .. import _pipe
from ._make import Sess, bundle_of, doc_of, first_doc, section_prints, settled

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


def _closes(w, family, slot, step="closed"):
    return sum(1 for a in w.trail.of(f"rider.{family}.{step}") if a["slot"] == slot)


def _families(w):
    return {n.split(".")[1] for n in w.trail.names() if n.startswith("rider.") and n.endswith(".opened")}


def _gone(w, s, slot=1):
    """Сессия слота закрыта и части канала её закрытие отработали: закрытие верхних модулей идёт после частей —
    ждём очередного (не любого) закрытия у каждого верхнего модуля этого слота."""
    fams = _families(w)
    before = {f: _closes(w, f, slot) for f in fams}
    s.close()
    assert fams and _pipe.wait(lambda: all(_closes(w, f, slot) > before[f] for f in fams)), \
        "закрытие сессии не отработано"


def _back(w, slot=1):
    """Новая сессия слота, и части канала её открытие отработали. Канал помечается живым раньше, чем части узнают
    о сессии (`channel_alive` — до `Part.opened`), а открытие верхних модулей идёт после частей: ждём очередного
    открытия у каждого верхнего модуля этого слота."""
    fams = _families(w)
    before = {f: _closes(w, f, slot, "opened") for f in fams}
    sess = Sess(w, slot)
    assert fams and _pipe.wait(lambda: all(_closes(w, f, slot, "opened") > before[f] for f in fams)), \
        "открытие сессии не отработано"
    return sess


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


@pytest.mark.parametrize("refused,mark,first,then", [
    ({"link"}, ["link"], ["contract"], ["link_unreverted"]),
    ({"env", "link"}, ["env"], ["contract"], ["env_unreverted", "contract"]),
])
def test_the_mark_makes_a_new_set(w, refused, mark, first, then):
    s, d = _settled(w)
    _ack(s, d, failed={x: WHY for x in refused})
    w.tick("slots.drift")
    _ack(s, d, failed={x: WHY for x in refused}, unreverted=mark)
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, first), (DRIFT, then)], "признак не дал нового набора"


def test_a_gateway_gone_after_an_unreverted_link_gets_no_all_clear(w):
    """Невернувшийся конфиг линка и уводит шлюз со связи: без связи о том, что сошлось, не знаем — отбоя нет."""
    s, d = _settled(w)
    _ack(s, d, failed={"link": WHY}, unreverted=["link"])
    w.tick("slots.drift")
    _gone(w, s)
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["link_unreverted"])], "отбой о шлюзе не на связи"
    assert w.slots.drift(1).told is True


def test_a_temporary_answer_after_an_unreverted_unit_gets_no_all_clear(w):
    s, d = _settled(w)
    _ack(s, d, failed={"env": WHY}, unreverted=["env"])
    w.tick("slots.drift")
    _ack(s, d, failed={"env": Reason("busy")}, retry=True)
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env_unreverted"])], "отбой по временному ответу"


def test_a_gateway_back_online_after_a_final_answer_gets_one_all_clear(w):
    """Сошлось, пока шлюз отвечал, а такт пришёлся на время без связи: отбоя нет, пока шлюз не вернётся; вернулся —
    ровно один."""
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _ack(s, d, failed={"env": WHY})
    w.tick("slots.drift")
    s.delta(bundle=bundle_of(d))
    _ack(s, d, applied=["env"])
    _gone(w, s)
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env"])], "отбой о шлюзе не на связи"
    _back(w)
    w.tick("slots.drift")
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env"]), (CLEARED, [])]


def test_a_temporary_answer_keeps_the_final_refusal_and_its_mark(w):
    s, d = _settled(w)
    _ack(s, d, failed={"env": WHY}, unreverted=["env"])
    _ack(s, d, failed={"env": Reason("busy")}, retry=True)
    assert _marks(w) == {"env": True}, "временный ответ стёр окончательный отказ"
    assert _kinds(w) == ["env_unreverted"]


def test_a_document_refused_whole_gets_no_all_clear(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _ack(s, d, failed={"env": WHY})
    w.tick("slots.drift")
    s.delta(bundle=bundle_of(d))
    _ack(s, d, failed={"*": Reason("missing_key")})
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env"])], "отбой при документе, отвергнутом целиком"


def test_a_temporary_answer_over_a_final_one_keeps_the_all_clear(w):
    """Окончательный ответ без отказов, затем временный на тот же документ: окончательный остаётся — сошлось, отбой
    приходит, отметка «сказано» снята."""
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _ack(s, d, failed={"env": WHY})
    w.tick("slots.drift")
    s.delta(bundle=bundle_of(d))
    _ack(s, d, applied=["env"])
    _ack(s, d, failed={"env": Reason("busy")}, retry=True)
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env"]), (CLEARED, [])], "временный ответ стёр окончательный"
    assert w.slots.drift(1).told is False


def test_a_temporary_answer_over_a_final_refusal_still_brings_the_document_again(w):
    """Окончательный отказ раздела, документ ушёл из-за других расходящихся разделов, затем временный ответ: запись
    остаётся окончательной, а повтор обещан — такт доставки шлёт тот же документ снова."""
    w.usable_slot(1)
    s = Sess(w, 1)
    s.snap(cfg={"gen": 0}, adapters=[])               # отпечатков нет — прочие разделы расходятся
    d = doc_of(s.until("cfg"))
    _ack(s, d, failed={"link": WHY})
    s.ack(d, failed={"*": Reason("busy", n=5)}, retry=True)
    s.settle()
    assert _marks(w) == {"link": False}
    start = len(s.got)
    w.tick("slots.deliver")
    again = [m for m in s.got[start:] + s.settle() if m.kind == "cfg"]
    assert again and doc_of(again[-1]).hash == d.hash, "после временного ответа документ не повторён"


def test_a_last_answer_that_is_not_final_on_this_document_gets_no_all_clear(w):
    """Последним пришёл временный ответ на другой документ: окончательного ответа на нынешний нет — отбоя нет."""
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _ack(s, d, failed={"env": WHY})
    w.tick("slots.drift")
    s.delta(bundle=bundle_of(d))
    s.raw("cfg_ack", {"gen": d.gen, "hash": "0" * 16, "applied": [], "wait": {}, "declined": {},
                      "failed": {"*": {"c": "busy"}}, "retry": True})
    s.settle()
    w.tick("slots.drift")
    assert _said(w) == [(DRIFT, ["env"])], "отбой без окончательного ответа на нынешний документ"
