"""Основа, пролежавшая весь переезд, и журнал гостя на диске резерва (journal/keep.py — приём,
journal/gjdisk.py — эпоха выше журнала гостя и его перенос, journal/route.py — `jstale` дома,
journal/c9.py и c9deliver.py — перенос с диска резерва; journal/epoch.py, follow.py — сторож следования).

Гость открылся аварийно и писал, основа всё это время лежала; резерв перезагрузился — гостя нет, его
журнал на диске. Основа возвращается держателем прежней эпохи и пишет:

- резерв её события не хранит, а отвечает «эпоха ушла» эпохой журнала гостя на диске — иначе после
  точки гостя легла бы вторая история линии;
- основа берёт эпоху строго выше журнала гостя (не равную: две истории одной эпохи) и забирает его
  журнал с диска резерва путём «вернуть без резерва»: частями, общим правилом переноса, одной сводкой;
  её свои события — её история под новой эпохой; базы сходятся (и у гостя следующего открытия);
- резерв успел открыть гостя заново — основа, вернувшись, следует, её правки уходят гостю хвостом;
- точка держателя раньше подтверждённого при уходе в следование (так быть не должно) — его события не
  применяются вовсе, администратору — одно уведомление о том, что данные перестали догонять; снимает
  остановку конец следования.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки людей на резерве ложатся у основы второй историей той же эпохи или теряются при
следующем открытии; основа применяет события держателя «как получится» — базы расходятся молча.
"""
from __future__ import annotations

import types

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.domain.services.reserve.journal import c9deliver
from awgbot.proto import events as ev
from awgbot.util.rsvjrn import event
from tests import eventkit, jrnequiv
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS, checked, sends
from tests.integration._reserve_open_layouts import duo, gcreate, names, orphans, rounds
from tests.integration.test_reserve_guest_open_tail import _back, _served

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

_TAIL_NOTES = (ev.evt_reserveJournal_tail_moved, ev.evt_reserveJournal_tail_replaced)


def _gone(duo) -> tuple[int, int]:
    """Гость писал и пропал (перезагрузка резерва): журнал гостя на диске, резерв моих не несёт;
    основа дома держателем прежней эпохи сделала «Пётр» и сверилась с резервом. (эпоха гостя, его точка)."""
    g_e, fork = _served(duo, "Гостевая", "Гостевая2")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    duo.edit("Пётр")
    duo.session(**{"in": "idle"})
    keep = duo.a.reserve_peer_state().get("jrn_keep") or {}
    assert keep.get("gj_e") == g_e and int(keep.get("gj_last") or 0) > fork, f"условие: журнал гостя на диске: {keep}"
    assert int(duo.a.db.jrn_meta()["epoch"]) < g_e, "условие: основа под прежней эпохой"
    return g_e, fork


def _a_st_to_b(duo) -> None:
    """Свежий `st` основы у резерва (её `jrn.mine`, в том числе отметка С9), сессия жива."""
    mine = duo.a.reserve_st_body()["jrn"]["mine"]
    checked("st", rm.peer_st(jrn={"mine": mine}))
    duo.b.rsv_update("rsv_peer_state", session=True, st_stale=False, jrn_mine=mine)


def _deliver_all(duo, notes: list) -> None:
    """Резерв доставляет основе журнал гостя с диска, пока не скажет «журнала нет»."""
    for _ in range(20):
        _a_st_to_b(duo)
        acts = duo.b.reserve_c9_deliver_tick()
        at_a = duo.b_to_a(acts)
        notes += rm.notices(at_a)
        duo.a_to_b(at_a)
        if sends(acts, "jc9none"):
            return
    raise AssertionError("доставка журнала гостя не закончилась")


def test_the_primary_back_under_its_old_epoch_takes_one_above_the_guest_journal_and_moves_it(duo, monkeypatch):
    monkeypatch.setattr(c9deliver, "time", types.SimpleNamespace(monotonic=duo.clock.monotonic))
    g_e, fork = _gone(duo)
    acts = duo.a.reserve_jrn_tick()
    assert sends(acts, "jev") and sends(acts, "jev")[0][1]["e"] < g_e, f"условие: основа шлёт прежней эпохой: {acts}"
    back = duo.a_to_b(acts)
    assert [(k, b["e"]) for k, b in sends(back)] == [("jstale", g_e)], f"резерв принял вторую историю: {back}"
    assert [event.head(r).n for r in duo.b_keep.events(after=fork)] == []
    notes = rm.notices(duo.b_to_a(back))
    m = duo.a.db.jrn_meta()
    assert (m["holder"], m["role"], int(m["epoch"])) == ("self", "holder", g_e + 1), m
    c9 = duo.a.rsv_get("rsv_c9")
    assert (c9.get("e"), c9.get("upto")) == (g_e, int(m["acked"])) == (g_e, fork), c9
    duo.clock.advance(RESEND_S + 1)
    acts = duo.a.reserve_jrn_tick()
    assert {b["e"] for _k, b in sends(acts, "jev")} == {g_e + 1}, f"свои события — не под новой эпохой: {acts}"
    duo.b_to_a(duo.a_to_b(acts))
    assert {event.head(r).e for r in duo.b_keep.events(after=fork)} == {g_e + 1}, "резерв не принял новую эпоху"
    _deliver_all(duo, notes)
    assert duo.a.rsv_get("rsv_c9") == {}, "отметка переноса осталась после «журнала нет»"
    got = names(duo.a.db)
    assert all(got.count(n) == 1 for n in ("Гостевая", "Гостевая2", "Пётр")), got
    assert orphans(duo.a.db) == []
    said = notes + [e for e in eventkit.take(duo.a) if e.kind in _TAIL_NOTES]   # Т-Ж5 числом — событием
    assert len([n for n in said if n.kind in _TAIL_NOTES and n.variant == "c9"]) == 1, said
    assert [n for n in notes if n.kind not in _TAIL_NOTES] == [], eventkit.names(notes)
    duo.clock.advance(RESEND_S + 1)
    duo.tick()
    duo.snapshot()
    res = duo.open_guest(button=False)
    assert (res.guest_events, res.guest_tail, res.base_tail) == (0, 0, 0), res
    with duo.as_guest():
        assert jrnequiv.diff(duo.a.db._connection(), duo.gdb._connection()) == [], "база гостя после переноса — не та"


def test_a_second_word_of_the_same_epoch_does_not_move_the_journal_again(duo):
    g_e, _fork = _gone(duo)
    back = duo.a_to_b(duo.a.reserve_jrn_tick())
    duo.b_to_a(back)
    first = (dict(duo.a.db.jrn_meta()), dict(duo.a.rsv_get("rsv_c9")))
    duo.b_to_a(back)                                              # повтор того же слова
    assert (dict(duo.a.db.jrn_meta()), dict(duo.a.rsv_get("rsv_c9"))) == first


def test_without_a_guest_journal_the_word_raises_the_epoch_as_before(duo):
    """Журнала гостя на диске нет: «эпоха ушла» дома — подъём до названной (восстановление из копии)."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    e = int(duo.a.db.jrn_meta()["epoch"]) + 3
    duo.a.reserve_jrn_in("jstale", checked("jstale", {"line": duo.line, "e": e}))
    m = duo.a.db.jrn_meta()
    assert (int(m["epoch"]), m["holder"], m["role"]) == (e, "self", "holder") and duo.a.rsv_get("rsv_c9") == {}


def test_a_guest_reopened_before_the_primary_is_back_is_followed_and_gets_its_edits_as_a_tail(duo):
    g_e, fork = _served(duo, "Гостевая", "Гостевая2")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    duo.edit("Пётр")                                              # основа ещё не на связи
    res = duo.open_guest(button=False)
    assert (res.epoch, res.role, res.fork) == (g_e, "holder", fork), res
    _back(duo)
    for db in (duo.a.db, duo.gdb):
        got = names(db)
        assert all(got.count(n) == 1 for n in ("Гостевая", "Гостевая2", "Пётр")), got
        assert orphans(db) == []


# ── сторож невозможного ─────────────────────────────────────────────────────

def _follow_with_fork(duo, fork: int) -> None:
    with duo.as_guest():
        gm = duo.gdb.jrn_meta()
    kv = duo.b.reserve_keep_view()
    kv.update(guest_e=int(gm["epoch"]), guest_fork=fork)
    rm.st_in(duo.a, caps=JCAPS, jrn={"keep": kv}, **{"in": "serving"})
    rm.go_away(duo.a, kind="dead")
    duo.a.reserve_epoch_sync()


def test_a_holder_fork_before_the_acked_stops_following_until_it_ends(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    acked = int(duo.a.db.jrn_meta()["acked"])
    _follow_with_fork(duo, acked - 2)
    m = duo.a.db.jrn_meta()
    assert (m["holder"], m["role"], int(m["applied"])) == ("peer", "follower", acked), m
    assert duo.a.rsv_get("rsv_follow").get("halt") == {"fork": acked - 2, "acked": acked}
    gcreate(duo, "Гостевая")
    at_a = rounds(duo)
    assert not sends(at_a, "jack") and int(duo.a.db.jrn_meta()["applied"]) == acked, at_a
    assert "Гостевая" not in names(duo.a.db), "события держателя применены «как получится»"
    assert duo.a.reserve_follow_lag_tick() == []
    told = eventkit.take(duo.a)
    assert [(e.kind, e.urgency, e.fields["reason"]) for e in told] == [(ev.evt_reserveJournal_follow_stalled, "silent", "halt")], \
        eventkit.said(duo.a)
    duo.a.reserve_follow_lag_tick()
    assert eventkit.take(duo.a) == [], "уведомление повторилось"
    duo.a.rsv_update("rsv_peer_state", jrn_keep={**(duo.a.reserve_peer_state().get("jrn_keep") or {}),
                                                 "guest_last": acked})
    duo.a.__dict__["_follow_seen_top"] = acked
    duo.a.reserve_follow_lag_tick()
    assert eventkit.take(duo.a) == [], "«снова следуют» при остановленном следовании"
    duo.a.reserve_stuck_home()
    duo.a.reserve_epoch_sync()
    assert duo.a.db.jrn_meta()["holder"] == "self" and not duo.a.rsv_get("rsv_follow").get("halt")


def test_a_fork_not_before_the_acked_follows_as_before(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    acked = int(duo.a.db.jrn_meta()["acked"])
    _follow_with_fork(duo, acked)
    assert not duo.a.rsv_get("rsv_follow").get("halt")
    gcreate(duo, "Гостевая")
    at_a = rounds(duo)
    assert sends(at_a, "jack") and "Гостевая" in names(duo.a.db)
    assert duo.a.reserve_follow_lag_tick() == [] and not eventkit.queued(duo.a, ev.evt_reserveJournal_follow_stalled)


def test_a_jstale_while_the_reserve_serves_with_a_fork_before_the_acked_stops_following(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    with duo.as_guest():
        gm = duo.gdb.jrn_meta()
    acked = int(duo.a.db.jrn_meta()["acked"])
    kv = duo.b.reserve_keep_view()
    kv.update(guest_e=int(gm["epoch"]), guest_fork=acked - 2)
    rm.st_in(duo.a, caps=JCAPS, jrn={"keep": kv}, **{"in": "serving"})
    duo.a.reserve_jrn_in("jstale", checked("jstale", {"line": duo.line, "e": int(gm["epoch"])}))
    m = duo.a.db.jrn_meta()
    assert (m["holder"], m["role"]) == ("peer", "follower"), m
    assert duo.a.rsv_get("rsv_follow").get("halt") == {"fork": acked - 2, "acked": acked}
