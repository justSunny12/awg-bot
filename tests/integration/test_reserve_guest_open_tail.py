"""Свой хвост гостя после открытия по журналу (journal/guestj_tail.py: _gj_open_tail, _gj_tail_move;
journal/guestj.py: такт; util/rsvjrn/opener.py — хвост в `jrn_tail`).

Открытие отложило хвостом записи гостя прежней эпохи, перекрытые у резерва историей основы большей
эпохи. Первый такт журнала гостя переносит их поверх своей базы общим правилом переноса (позднее
решение главнее): правки гостя на месте и не на чужих строках, перенесённое — событиями его эпохи с
точки + 1 подряд, журнал на диске — под эту эпоху (сегмент с точки + 1, прежние записи после точки
хвоста убраны), администратору — одна сводка. Боту резерва ничего не говорится, вебхук не
запрашивается, основе хвост не идёт; база отказала — повтор через RESEND_S. После возвращения
основы базы двух сторон сходятся. Перезагрузка резерва сразу после открытия, посреди переноса и после
него открывает то же — без потери и без двойного переноса; перезапуск процесса гостя посреди
доделывает диск по отметке.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки людей на резерве теряются или ложатся дважды; основа ждёт номер, которого гость
не пришлёт (вечная досылка); хвост уходит основе, которая его не примет; после перезагрузки резерва
открывается прежний хвост поверх уже перенесённого.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.proto import events as ev
from awgbot.util.rsvjrn import event
from awgbot.util.rsvjrn.segments import Store
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import (_START, _FUTURE, disk, disk_raw, duo, gcreate, names, orphans,
                                                      reopen, to_keep)
from tests.integration.test_reserve_guest_rearm import REARM, _restart_guest
from tests.integration.test_reserve_guest_rearm_numbers import _delivered, _primary_back, _rounds

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _served(duo, *guest: str) -> tuple[int, int]:
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    for name in guest:
        gcreate(duo, name)
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        duo.g.guest_jrn_tick()
    return int(m["epoch"]), int(m["acked"])


def _layout(duo, monkeypatch, kind: str) -> int:
    """Раскладка с хвостом гостя к открытию (у резерва — события основы большей эпохи после точки
    гостя). Эпоха гостя до неё."""
    g_e, fork = _served(duo, "Гостевая", "Гостевая2")
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")
    if kind == "beside":                                          # доставка при живом журнале гостя
        evs = duo.a.db.jrn_events_after(fork, 100, epoch=g_e + 1)
        duo.b_keep.append_events([event.seal_event(duo.a.reserve_k(), duo.line, x) for x in evs])
        return g_e
    with duo.as_guest():
        if kind == "hold":
            duo.g.reserve_quorum_adopt(g_e + 1, "DUMMY-voter")
        else:
            duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
    duo.b_to_guest(to_keep(duo, fork, g_e + 1))
    if kind == "rearm_broken":                                    # возврат права записи, обрыв до сегмента эпохи
        with duo.as_guest():
            duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
        duo.mp.setattr(duo.b, "reserve_peer_seen", lambda: "down")
        duo.b.reserve_guest_rearm_take()

        def died(*_a, **_k):
            raise RuntimeError("DUMMY: пропало питание")
        with monkeypatch.context() as m:
            m.setattr(Store, "put_epoch", died)
            with duo.as_guest(), pytest.raises(RuntimeError):
                duo.g.guest_jrn_in("takeover", dict(REARM))
    return g_e


def _tick(duo) -> list[tuple[str, dict]]:
    with duo.as_guest():
        return duo.g.guest_jrn_tick()


def _back(duo) -> None:
    """Основа вернулась и следует за гостем: его события — ей (то, что ушло, пока её не было, — повтором
    по сроку), базы сходятся."""
    duo.seen = {"v": "down"}
    _primary_back(duo)
    duo.clock.advance(RESEND_S + 1)
    _delivered(duo, _rounds(duo))


def _reopen(duo):
    """Перезагрузка резерва; (итог открытия, точка хвоста из отметки)."""
    res = reopen(duo)
    with duo.as_guest():
        return res, int(duo.g.rsv_get("rsv_tail").get("F") or 0)


def _moved(duo, res, f_tail: int) -> None:
    """Хвост перенесён: правки гостя на месте один раз, без сирот; хвоста и отметок нет; события новой
    эпохи — с точки + 1 подряд; на диске после точки хвоста — только они."""
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        got = names(duo.gdb)
        assert got.count("Гостевая") == 1 and got.count("Гостевая2") == 1 and "Пётр" in got, got
        assert orphans(duo.gdb) == []
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == [] and duo.g.rsv_get("rsv_tail") == {}
        qlog = duo.g.rsv_get("rsv_qlog")
        assert not qlog.get("open_tail") and not qlog.get("rearm"), qlog
        assert not duo.g.guest_jrn_take_tg(), "хвост после открытия попросил вебхук"
        mine = [x.i for x in duo.gdb.jrn_events_after(res.fork, 1000, epoch=int(m["epoch"]))]
        assert mine and mine == list(range(res.fork + 1, res.fork + 1 + len(mine))), mine
        assert all(e == int(m["epoch"]) for e, n in disk_raw(duo) if n > f_tail), disk_raw(duo)
        assert [n for e, n in disk(duo) if n > res.fork] == mine


@pytest.mark.parametrize("kind", ["wait", "hold", "beside", "rearm_broken"])
def test_the_first_tick_moves_the_tail_and_the_two_bases_converge(duo, monkeypatch, kind):
    _layout(duo, monkeypatch, kind)
    res, f = _reopen(duo)
    assert res.guest_tail in (4, 8) and res.guest_events == 0, res
    out = _tick(duo)
    assert not [k for k, _b in out if k in ("jtail", "jro")], out
    _moved(duo, res, f)
    with duo.as_guest():
        notes = duo.g.guest_jrn_notes() + eventkit.queued(duo.g, ev.evt_reserveJournal_tail_moved)   # числом — событием
    assert [(n.kind, n.variant) for n in notes] == [(ev.evt_reserveJournal_tail_moved, "open")], notes
    _back(duo)
    got = names(duo.a.db)
    assert got.count("Гостевая") == 1 and got.count("Пётр") == 1, got


@pytest.mark.parametrize("later", ["primary", "guest"])
def test_a_clash_in_the_tail_is_settled_by_the_later_decision_on_both_sides(duo, monkeypatch, later):
    """Ивана переименовали и гость (запись хвоста), и основа событием большей эпохи у резерва: после
    переноса у обеих одно имя — более позднего решения; сводка одна — со спорным."""
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    with duo.as_guest():
        duo.gdb.update_client_fields(cid, name="Иван гостя")
        g_e, fork = int(duo.gdb.jrn_meta()["epoch"]), int(duo.gdb.jrn_meta()["acked"])
        duo.g.guest_jrn_tick()
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.a.db.update_client_fields(cid, name="Иван основы")
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
    duo.b_to_guest(to_keep(duo, fork, g_e + 1))
    res, f = _reopen(duo)
    assert res.guest_tail == 1, res
    if later == "guest":                                          # часы гостя: его правка — позже
        conn = duo.gdb._connection()
        conn.execute("UPDATE jrn_tail SET at = ?", ("2099-01-01T00:00:00.000+00:00",))
        conn.commit()
    _tick(duo)
    want = "Иван основы" if later == "primary" else "Иван гостя"
    with duo.as_guest():
        assert duo.gdb.get_client(cid).name == want
        assert duo.g.guest_jrn_notes() == []
        notes = [e for e in eventkit.queued(duo.g)
                 if e.kind in (ev.evt_reserveJournal_tail_moved, ev.evt_reserveJournal_tail_replaced)]
    assert [(n.kind, n.variant) for n in notes] == [(ev.evt_reserveJournal_tail_replaced, "open")], notes
    _back(duo)
    assert duo.a.db.get_client(cid).name == want, "у основы итог другой, чем у гостя"


# ── отказ базы, молчание хвоста ─────────────────────────────────────────────

def test_a_refused_move_keeps_the_tail_silent_and_is_retried(duo, monkeypatch):
    _layout(duo, monkeypatch, "wait")
    res, f = _reopen(duo)
    real = duo.gdb.jrn_rebase

    def refused(*_a, **_k):
        raise sqlite3.OperationalError("DUMMY: database is locked")
    monkeypatch.setattr(duo.gdb, "jrn_rebase", refused)
    out = _tick(duo)
    assert not [k for k, _b in out if k == "jtail"], out
    with duo.as_guest():
        assert len(duo.gdb.jrn_tail_rows(("open",))) == res.guest_tail and duo.g.rsv_get("rsv_qlog").get("open_tail")
        assert duo.g.guest_jrn_notes() == [] and not eventkit.queued(duo.g, ev.evt_reserveJournal_tail_moved)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", real)
    assert not [k for k, _b in _tick(duo) if k == "jtail"]
    with duo.as_guest():
        assert len(duo.gdb.jrn_tail_rows(("open",))) == res.guest_tail, "повтор раньше срока"
    duo.clock.advance(RESEND_S + 1)
    _tick(duo)
    _moved(duo, res, f)


def test_the_open_tail_is_not_the_rearm(duo, monkeypatch):
    """Перенос после открытия — не возврат права записи: отметки возврата нет, боту резерва — ни слова,
    эпоха и точка — те, что дало открытие."""
    _layout(duo, monkeypatch, "wait")
    res, f = _reopen(duo)
    with duo.as_guest():
        before = duo.gdb.jrn_meta()
    out = _tick(duo)
    with duo.as_guest():
        after = duo.gdb.jrn_meta()
        assert not duo.g.rsv_get("rsv_qlog").get("rearm")
    assert (after["epoch"], after["fork_i"], after["holder"]) == (before["epoch"], before["fork_i"], "self")
    assert all(k == "jev" or k == "jcnt" for k, _b in out), out
    assert int(after["fork_i"]) == res.fork


# ── перезагрузка резерва и перезапуск гостя ─────────────────────────────────

def _after_move(duo) -> tuple[list[str], list[tuple]]:
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        return names(duo.gdb), [(x.i, x.t, x.op, x.k, x.c) for x in
                                duo.gdb.jrn_events_after(int(m["fork_i"]), 1000, epoch=int(m["epoch"]))]


def test_a_reboot_right_after_the_open_opens_the_same_tail(duo, monkeypatch):
    _layout(duo, monkeypatch, "wait")
    res, f = _reopen(duo)
    with duo.as_guest():
        tail = duo.gdb.jrn_tail_rows(("open",))
    again, f = _reopen(duo)
    with duo.as_guest():
        assert again == res and duo.gdb.jrn_tail_rows(("open",)) == tail
    _tick(duo)
    _moved(duo, again, f)


def test_a_reboot_in_the_middle_of_the_move_moves_it_once(duo, monkeypatch):
    """Перенос в базе прошёл, журнал на диске — нет (резерв перезагрузился): база собирается заново с
    прежним хвостом и переносит его один раз."""
    _layout(duo, monkeypatch, "wait")
    reopen(duo)

    def died(*_a, **_k):
        raise RuntimeError("DUMMY: пропало питание")
    with monkeypatch.context() as m:
        m.setattr(duo.g, "_gj_rearm_disk", died)
        with pytest.raises(RuntimeError):
            _tick(duo)
    res, f = _reopen(duo)
    assert res.guest_tail == 8, res
    _tick(duo)
    _moved(duo, res, f)


def test_a_guest_restart_in_the_middle_of_the_move_finishes_the_disk(duo, monkeypatch):
    _layout(duo, monkeypatch, "wait")
    res, f = _reopen(duo)

    def died(*_a, **_k):
        raise RuntimeError("DUMMY: процесс гостя остановлен")
    with monkeypatch.context() as m:
        m.setattr(duo.g, "_gj_rearm_disk", died)
        with pytest.raises(RuntimeError):
            _tick(duo)
    _restart_guest(duo)
    with duo.as_guest():
        assert duo.g.rsv_get("rsv_qlog").get("open_tail"), "подготовка: обрыв не там"
    _tick(duo)
    _moved(duo, res, f)
    was = _after_move(duo)
    reopen(duo)
    assert _after_move(duo) == was, "после перезагрузки резерва — не то, что после переноса"


@pytest.mark.parametrize("cleanup", ["done", "broken"])
def test_a_reboot_after_the_move_opens_the_new_epoch(duo, monkeypatch, cleanup):
    """После переноса (и при обрыве на уборке прежних записей диска, когда сегмент новой эпохи уже
    записан): перезагрузка открывает новую эпоху целиком — без прежнего хвоста и без второго переноса."""
    g_e = _layout(duo, monkeypatch, "wait")
    _res, f0 = _reopen(duo)
    if cleanup == "broken":
        def died(*_a, **_k):
            raise RuntimeError("DUMMY: пропало питание посреди уборки")
        with monkeypatch.context() as m:
            m.setattr(Store, "drop_events_after", died)
            with pytest.raises(RuntimeError):
                _tick(duo)
        assert any(e == g_e and n > f0 for e, n in disk_raw(duo)), "подготовка: уборка не оборвалась"
    else:
        _tick(duo)
        gcreate(duo, "После")
        _tick(duo)
    was = _after_move(duo)
    res, f = _reopen(duo)
    assert res.guest_tail == 0 and res.base_tail == 0, res
    assert _after_move(duo) == was, "после перезагрузки резерва — не то, что после переноса"
    _back(duo)


def test_new_decisions_before_the_first_tick_go_with_the_new_epoch(duo, monkeypatch):
    """Решение человека до первого такта — событием новой эпохи с точки + 1; перенос ложится после
    него, на диске — всё подряд."""
    _layout(duo, monkeypatch, "wait")
    res, f = _reopen(duo)
    with duo.as_guest():
        duo.gdb.create_client("Ранний", 1, _START, _FUTURE, "INV-DUMMY-early")
    _tick(duo)
    _moved(duo, res, f)
    assert "Ранний" in names(duo.gdb)


# ── числа открытия: процесс открытия и бот резерва ──────────────────────────

@pytest.mark.parametrize("nums", [(0, 0, 0), (8, 0, 0), (0, 6, 0), (0, 0, 3), (4, 0, 2)])
def test_the_open_process_passes_the_tail_and_gap_numbers_only_when_there_are_any(duo, monkeypatch, nums):
    from awgbot.util.rsvjrn import opener
    from tools import rsvopen
    tail, btail, ggap = nums
    duo.journal_on()
    got = opener.Opened(gap_n=5, lost=1, guest_tail=tail, base_tail=btail, guest_gap_n=ggap)
    monkeypatch.setattr(opener, "build", lambda *a, **k: got)
    jinfo = rsvopen._journal(duo.a.reserve_k(), {}, button=False)
    want = {"jgap": 5, "jlost": 1, **{k: v for k, v in (("jtail", tail), ("jbtail", btail), ("jggap", ggap)) if v}}
    assert jinfo == want, jinfo


@pytest.mark.parametrize("fields", [{"jtail": 8}, {"jbtail": 6}, {"jggap": 3}, {}])
def test_the_reserve_logs_the_open_numbers_and_tells_nobody(duo, monkeypatch, caplog, fields):
    """Числа хвостов и разрыва журнала гостя — строкой журнала бота резерва, без уведомления."""
    import logging
    from awgbot.infra import rsvzone
    duo.journal_on()
    duo.b.rsv_update("rsv_in", state="taking", kind="dead", gen=3)
    monkeypatch.setattr(rsvzone, "open_status", lambda: {"step": "clone_up", "jgap": "0", "jlost": "0",
                                                         **{k: str(v) for k, v in fields.items()}})
    monkeypatch.setattr(rsvzone, "state", lambda *a: {})
    with caplog.at_level(logging.WARNING, logger="awgbot.services"):
        acts = duo.b._tick_taking(duo.b._inn())
    assert ("send", "up", {}) in acts and rm.notices(acts) == [], acts
    assert not eventkit.queued(duo.b, ev.evt_reserveJournal_open_gap), eventkit.said(duo.b)
    said = [tuple(r.args) for r in caplog.records if r.levelno == logging.WARNING and isinstance(r.args, tuple)
            and len(r.args) == 3 and all(isinstance(x, int) for x in r.args)]
    want = (fields.get("jtail", 0), fields.get("jbtail", 0), fields.get("jggap", 0))
    assert said == ([want] if fields else []), [r.getMessage() for r in caplog.records]
