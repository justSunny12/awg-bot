"""Непереданный хвост из открытия на пути «основа дома, гость жив, `back`» — не молча (journal/handover:
`reserve_released_jrn_in`, `_released_unmoved_home`; journal/c9 `reserve_c9_notes`, c9wait `reserve_c9_drop`;
journal/tail_notes `_c9_unmoved_notes`).

Основа дома после сорванного переезда держит отметку С9 под эпоху гостя; её `back` остановил живого гостя, а
тот не перенёс хвост из открытия и назвал число его записей (`released{unmoved}`). Основа кладёт число в
отметку С9 той же эпохи; когда отметка закрывается — фактом (`jc9none`), при возврате или «не ждать», —
администратор получает ту же строку о неприменённых правках, что в итоге возврата: строкой в сводке С9, а
если сводки нет — отдельным уведомлением сводки С9. Отметки нет или она другой эпохи — ждать нечего, сразу
отдельным уведомлением. Число не по форме, вне дома — как прежде, пропущено.

Путь рычага «вернуть без резерва» — как есть: при живом госте число доходит в возврате и строка одна, в итоге
возврата; при мёртвом — своё уведомление о несохранённых правках.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки людей на резерве пропадают вместе с зоной, а администратор основы о них не узнаёт; или
узнаёт дважды.
"""
from __future__ import annotations

import pytest

from awgbot.domain.notices import reserve_tail as rt
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS
from tests.integration._reserve_open_layouts import duo
from tests.integration.test_reserve_guest_open_tail_unmoved import BAD, _release, _to_primary, _unmoved_guest

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _home_with_c9(duo) -> tuple[int, int]:
    """Гость уступил эпоху основе, не перенеся хвост из открытия; основа дома с отметкой С9 под его эпоху
    (как по роли эпохи после сорванного переезда). (число записей хвоста, эпоха гостя)."""
    n = _unmoved_guest(duo)
    with duo.as_guest():
        guest_e = int(duo.gdb.jrn_meta()["epoch"])
    assert duo.a.reserve_out() == "home", "условие: основа дома"
    duo.a.reserve_c9_arm(guest_e)
    duo.b.rsv_update("rsv_in", state="releasing")
    duo.b.rsv_update("rsv_peer_state", caps=list(JCAPS))
    return n, guest_e


def _number_at_home(duo) -> tuple[int, dict]:
    """Гость остановлен и назвал число; слово резерва — основе, которая дома."""
    n, _e = _home_with_c9(duo)
    body = _to_primary(duo, _release(duo))
    assert body.get("unmoved") == n, body
    assert duo.a.reserve_released_jrn_in(body["epoch"], body["last"], body["unmoved"]) == []
    return n, body


def _line(duo, n: int) -> str:
    return rt.jrn_lost(duo.a.reserve_peer_name(), 1, n)


def _none(duo, e: int | None = None) -> list:
    """Резерв: журнала гостя этой эпохи у него больше нет — отметка С9 снимается фактом."""
    c9 = duo.a.rsv_get("rsv_c9")
    return rm.notices(duo.a.reserve_c9_none_in({"e": int(c9.get("e") or e or 0), "last": int(c9.get("upto") or 0)}))


def test_the_number_goes_into_the_c9_mark_and_its_closure_tells_it_alone(duo):
    n, body = _number_at_home(duo)
    assert duo.a.rsv_get("rsv_c9").get("unmoved") == n
    eventkit.take(duo.a)
    assert _none(duo) == []
    notes = rm.said_notes(duo.a)
    assert eventkit.names(notes) == [ev.name(ev.evt_reserveJournal_tail_replaced, "c9")], eventkit.names(notes)
    assert notes[0].text == _line(duo, n) and notes[0].silent
    assert duo.a.rsv_get("rsv_c9") == {}
    assert _none(duo, int(body["epoch"])) == [] and not eventkit.take(duo.a), "строка второй раз"


def test_with_a_c9_summary_the_number_is_its_line(duo):
    n, _body = _number_at_home(duo)
    duo.a.rsv_update("rsv_c9", moved=2)
    eventkit.take(duo.a)
    assert _none(duo) == []
    # строка о непереданном — полем сводки С9 (шаблон кладёт её под сводку через пустую строку)
    said = [(e.name, e.fields) for e in eventkit.take(duo.a) if e.kind == ev.evt_reserveJournal_tail_moved]
    assert said == [(ev.name(ev.evt_reserveJournal_tail_moved, "c9"),
                     {"peer": duo.a.reserve_peer_name(), "moved": 2, "unmoved": n})], said


def test_the_return_closing_the_mark_tells_it_once(duo):
    n, _body = _number_at_home(duo)
    duo.a.rsv_update("rsv_c9", moved=2)
    eventkit.take(duo.a)
    assert duo.a.reserve_c9_notes() == []
    said = [e.fields.get("unmoved") for e in eventkit.take(duo.a) if e.kind == ev.evt_reserveJournal_tail_moved]
    assert said == [n], said
    assert duo.a.reserve_c9_notes() == [] and not eventkit.take(duo.a)


def test_dont_wait_tells_the_number_beside_its_own_notice(duo, monkeypatch):
    n, _body = _number_at_home(duo)
    monkeypatch.setattr(duo.a, "reserve_c9_drop_why", lambda: "")
    eventkit.take(duo.a)
    assert duo.a.reserve_c9_drop() == []
    told = rm.told(duo.a)
    assert [(e.kind, e.variant) for e in told] == [(ev.evt_reserveJournal_wait_dropped, ""),
                                                   (ev.evt_reserveJournal_tail_replaced, "c9")], [e.name for e in told]
    assert rm.shown(told[1]) == _line(duo, n) and told[1].urgency == "silent"
    assert (told[0].role, told[0].fields) == ("admin", {"peer": duo.a.reserve_peer_name()}), told[0]


def test_without_a_mark_of_that_epoch_the_number_is_told_at_once(duo):
    n, guest_e = _home_with_c9(duo)
    body = _to_primary(duo, _release(duo))
    duo.a.rsv_put("rsv_c9", None)
    eventkit.take(duo.a)
    assert not rm.notices(duo.a.reserve_released_jrn_in(body["epoch"], body["last"], body["unmoved"]))
    notes = rm.said_notes(duo.a)
    assert eventkit.names(notes) == [ev.name(ev.evt_reserveJournal_tail_replaced, "c9")] and \
        notes[0].text == _line(duo, n), eventkit.names(notes)
    duo.a.reserve_c9_arm(guest_e + 5)
    eventkit.take(duo.a)
    assert not rm.notices(duo.a.reserve_released_jrn_in(body["epoch"], body["last"], body["unmoved"]))
    notes = rm.said_notes(duo.a)
    assert [x.text for x in notes] == [_line(duo, n)]
    assert "unmoved" not in duo.a.rsv_get("rsv_c9"), "число легло в отметку другой эпохи"


@pytest.mark.parametrize("value", BAD, ids=repr)
def test_a_number_not_in_form_at_home_is_skipped_as_before(duo, value):
    _n, _e = _home_with_c9(duo)
    body = _to_primary(duo, _release(duo))
    assert duo.a.reserve_released_jrn_in(body["epoch"], body["last"], value) == []
    assert "unmoved" not in duo.a.rsv_get("rsv_c9")
    assert _none(duo) == []


def test_away_from_home_a_released_is_skipped_as_before(duo):
    n, _e = _home_with_c9(duo)
    body = _to_primary(duo, _release(duo))
    rm.go_away(duo.a, kind="dead")
    assert duo.a.reserve_released_jrn_in(body["epoch"], body["last"], n) == []
    assert "unmoved" not in duo.a.rsv_get("rsv_c9")


# ── рычаг «вернуть без резерва» — как есть ──────────────────────────────────

def test_the_lever_with_a_live_guest_tells_the_number_once_in_the_return_summary(duo):
    n, _e = _home_with_c9(duo)
    duo.a.rsv_update("rsv_out", await_merge=True)
    duo.a.reserve_set_out("returning", kind="dead", gen=7)
    duo.a._out_step("back_req", 300)
    body = _to_primary(duo, _release(duo))
    duo.a.rsv_update("rsv_c9", upto=int(body["last"]))
    acts = duo.a.reserve_released_jrn_in(body["epoch"], body["last"], body["unmoved"])
    assert ("take_tg",) in acts, acts
    eventkit.take(duo.a)
    assert not rm.notices(duo.a.reserve_wiped_in())
    notes = rm.said_notes(duo.a)
    texts = [x.text for x in notes]
    assert sum(t.count(_line(duo, n)) for t in texts) == 1, texts
    assert not [x for x in notes if x.fields.get("unmoved")], "строка о непереданном — дважды"
    (returned,) = eventkit.of(notes, ev.evt_reserveSwitch_returned)
    assert _line(duo, n) in returned.text
    assert duo.a.rsv_get("rsv_c9") == {}


def test_the_lever_with_a_dead_guest_has_its_own_notice(duo):
    _n, _e = _home_with_c9(duo)
    duo.a.rsv_update("rsv_out", await_merge=True)
    rm.st_in(duo.a, caps=JCAPS, **{"in": "idle"})
    duo.a._lv.state = "ok"                                        # живость — словом канала, не одним st
    eventkit.take(duo.a)
    assert not rm.notices(duo.a.reserve_out_tick())
    notes = rm.said_notes(duo.a)
    assert eventkit.of(notes, ev.evt_reserveSwitch_forced_without_merge), eventkit.names(notes)
    assert not eventkit.of(notes, ev.evt_reserveJournal_tail_replaced), eventkit.names(notes)
    assert duo.a.rsv_get("rsv_c9") == {}
