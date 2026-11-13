"""Отметка С9 прошлого эпизода, не закрытая к новому (journal/c9 `reserve_c9_arm`): заменяя её
отметкой новой эпохи, основа не роняет её сводку (перенесено, заменено, непереданный хвост из
открытия гостя) — сводка едет в новой отметке (`prev`) и уходит администратору тем же событием
сводки хвоста С9: в итоге возврата, тактом дома, при «не ждать» новой. Отметка другой эпохи,
снятая при released, — тоже со своей сводкой.

Цена ошибки: администратор так и не узнаёт, что правки гостя прошлого эпизода частью перенесены
или заменены более поздними решениями, а часть хвоста из открытия не применена вовсе.
"""
from __future__ import annotations

import pytest

from awgbot.infra import awg
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo
from tests.integration._reserve_move import notices
from tests.integration.test_reserve_c9_mark import _returning_holder_with_c9
from tests.integration.test_reserve_c9_wait import _home_with_c9

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

C9 = ev.evt_reserveJournal_tail_moved


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    d.fake = fake_awg
    yield d
    d.close()


def _mark(svc, e: int, **over) -> dict:
    c9 = {"e": e, "F": 3, "upto": 6, "moved": 0, "disputed": [], "total": 0, "at": "2026-11-10T10:00:00+03:00",
          "at_ts": 1.0, "k": svc.reserve_k().hex(), **over}
    svc.rsv_put("rsv_c9", c9)
    return c9


def _c9_said(svc) -> list:
    """События сводки С9 числом, выпущенные с прошлого взгляда (очередь забирается вся)."""
    return [e for e in eventkit.take(svc) if e.kind == C9 and e.variant == "c9"]


def _summary_of(svc, notes, moved: int, unmoved: int = 0) -> list:
    """Сводки С9 о `moved` перенесённых (и о `unmoved` непереданных — полем события): события очереди;
    уведомлений сводки числом (`notes`) нет."""
    assert not eventkit.of(notes, C9), eventkit.names(notes)
    name = svc.reserve_peer_name()
    return [e for e in _c9_said(svc) if e.fields["peer"] == name and e.fields["moved"] == moved
            and int(e.fields.get("unmoved") or 0) == unmoved]


@pytest.mark.parametrize("prev", [True, False], ids=["prev-mark", "no-mark"])
def test_the_c9_summary_of_a_previous_episode_reaches_the_admin_with_the_return(duo, prev):
    """Дома ждётся хвост прошлой эпохи (перенесено 3, хвост из открытия 2 не передан) — и начинается
    новый отъезд; возврат с журналом берёт эпоху, сверка роли заменяет отметку отметкой новой эпохи.
    Итог возврата несёт сводку прошлой — один раз; без отметки — сводок С9 нет."""
    a = duo.a
    duo.journal_on()
    duo.edit("Анна")
    duo.tick()
    if prev:
        _mark(a, int(a.db.jrn_meta()["epoch"]), moved=3, unmoved=2)
    rm.go_away(a)
    rm.st_in(a, **{"in": "serving", "caps": duo.b_caps, "jrn": {"keep": duo.b.reserve_keep_view()}})
    a._lv.state = "ok"
    a.reserve_epoch_sync()
    assert a.reserve_following()
    a.reserve_set_out("returning", kind="button", gen=7, step="back_req")
    a._out_step("back_req", 300)
    m = a.db.jrn_meta()
    assert ("take_tg",) in a.reserve_released_jrn_in(int(m["epoch"]), int(m["applied"]))
    a.reserve_epoch_sync()
    notes = notices(a._return_done([]))
    if prev:
        assert len(_summary_of(a, notes, 3, unmoved=2)) == 1, eventkit.names(notes)
    else:
        assert not eventkit.of(notes, C9) and not eventkit.of(notes, ev.evt_reserveJournal_tail_replaced), \
            eventkit.names(notes)
        assert not _c9_said(a), "сводка С9 без отметки"
    assert a.rsv_get("rsv_c9") == {}


def test_the_replaced_marks_summary_travels_in_the_new_mark_and_the_home_tick_says_it_once(mv):
    """Замена отметки: её сводка — в новой (`prev`); такт дома говорит её сразу, даже пока новую
    снять нельзя, и только раз; новая отметка остаётся ждать своё."""
    svc = mv.svc
    _mark(svc, 4, moved=2)
    svc.reserve_c9_arm(5)
    c9 = svc.rsv_get("rsv_c9")
    assert c9.get("e") == 5 and [p.get("moved") for p in c9.get("prev") or []] == [2], c9
    svc.rsv_update("rsv_peer_state", session=False)       # резерв не на связи: новую отметку не снять
    first = svc.reserve_c9_settle()
    assert len(_summary_of(svc, first, 2)) == 1, eventkit.names(first)
    assert svc.rsv_get("rsv_c9").get("e") == 5 and not svc.rsv_get("rsv_c9").get("prev")
    svc.reserve_c9_settle()
    assert not _c9_said(svc), "сводка прошлой отметки сказана дважды"


def test_a_chain_of_replacements_says_every_summary_oldest_first(mv):
    svc = mv.svc
    _mark(svc, 4, moved=1)
    svc.reserve_c9_arm(5)
    svc.rsv_update("rsv_c9", moved=2)
    svc.reserve_c9_arm(6)
    notes = svc.reserve_c9_notes()
    assert not eventkit.of(notes, C9), eventkit.names(notes)
    said = [(e.fields["peer"], e.fields["moved"]) for e in _c9_said(svc)]
    name = svc.reserve_peer_name()
    assert said == [(name, 1), (name, 2)], said


def test_a_mark_with_nothing_to_say_leaves_no_summary(mv):
    svc = mv.svc
    _mark(svc, 4)
    svc.reserve_c9_arm(5)
    assert "prev" not in svc.rsv_get("rsv_c9")
    assert svc.reserve_c9_notes() == [] and not _c9_said(svc)


def test_dont_wait_says_the_summaries_of_the_marks_it_replaced(duo):
    """«Не ждать» снимает нынешнюю отметку; сводки отметок, которые она заменила, — окончательные."""
    _home_with_c9(duo)
    duo.a.rsv_update("rsv_c9", prev=[{"e": 1, "moved": 4, "disputed": [], "total": 0, "unmoved": 0}])
    notes = duo.a.reserve_c9_drop()
    assert len(_summary_of(duo.a, notes, 4)) == 1, eventkit.names(notes)


def test_a_mark_of_another_epoch_dropped_at_released_says_its_summary(duo):
    c9 = _returning_holder_with_c9(duo)
    duo.a.rsv_update("rsv_c9", e=int(c9["e"]) - 1, moved=3)   # отметка прежнего эпизода
    acts = duo.a.reserve_released_jrn_in(int(c9["e"]), int(c9["upto"]) + 3)
    assert ("take_tg",) in acts, acts
    assert len(_summary_of(duo.a, notices(acts), 3)) == 1, acts
    assert duo.a.rsv_get("rsv_c9") == {}
