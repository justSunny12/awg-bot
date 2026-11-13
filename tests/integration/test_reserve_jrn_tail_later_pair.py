"""Хвост старой эпохи на паре — «позднее решение главнее» во всех путях переноса (journal/tail,
c9, guestj, tail_notes; util/rsvjrn/rebase): основа, резерв и гость на трёх базах — мир
tests/integration/_reserve_jrn_duo.py.

- авария: правки основы перед аварией против правок гостевого экземпляра после открытия — в
  обе стороны; после доставки событий основе базы сошлись, уведомление — одно;
- «вернуть без резерва»: решение основы подтверждено резервом и удалено до прихода правок
  гостя — момент из записи моментов; в обе стороны; уведомление одно;
- свой хвост основы, не принятый гостем, переносит она сама после возврата — в обе стороны,
  уведомление одно, вариант своего хвоста;
- свой хвост гостя при возврате ему права записи: значение основы без её события (база
  разошлась не её решением) остаётся; уведомление — одно, гостевым экземпляром, вариант
  возврата права записи, имена сторон — из его состояния;
- уведомления: ничего не заменено — прежнее «перенесено», заменено — сводное с вариантом.

Цена ошибки: позднее решение одной стороны тихо отменено ранней правкой другой; базы основы
и резерва расходятся; администратор получает список «разбери глазами» или несколько
сообщений об одном переносе.
"""
from __future__ import annotations

import pytest

from awgbot.infra import awg
from awgbot.proto import events as ev
from awgbot.util.rsvjrn import moments
from awgbot.util.rsvjrn.rebase import HOLDER, TAIL
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo
from tests.integration.test_reserve_guest_rearm import REARM, _opened
from tests.integration.test_reserve_jrn_tail_pair import (_ago, _c9_return_done, _c9_world, _crash,
                                                          _guest_rename_ivan, _jtail_parts, _rename_ivan, _return_to_done,
                                                          _to_guest)

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

FUTURE_AT = "2099-01-01T00:00:00.000+00:00"
TAIL_NOTES = (ev.evt_reserveJournal_tail_moved, ev.evt_reserveJournal_tail_replaced)


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    d.fake = fake_awg
    yield d
    d.close()


def _tail_notes(notes: list) -> list:
    return [n for n in notes if n.kind in TAIL_NOTES]


def _later_tail_at(db) -> None:
    """Часы стороны хвоста: её правки — позже всех решений второй стороны."""
    conn = db._connection()
    conn.execute("UPDATE jrn_tail SET at = ?", (FUTURE_AT,))
    conn.commit()


# ── авария ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("later", ["guest", "primary"])
def test_after_a_crash_the_later_rename_wins_on_both_bases_with_one_notice(duo, later):
    ids = _crash(duo, tail=_rename_ivan, guest=_guest_rename_ivan)
    if later == "primary":
        _later_tail_at(duo.a.db)
    want = "Иван здесь" if later == "primary" else "Иван на резерве"
    duo.b_to_a(duo.guest_to_b(_to_guest(duo, "jtail", _jtail_parts(duo))))
    with duo.as_guest():
        assert duo.gdb.get_client(ids["ivan"]).name == want
    (d,) = duo.a.rsv_get("rsv_out")["tail_report"]["disputed"]
    assert d["won"] == (TAIL if later == "primary" else HOLDER), d
    told = _tail_notes(_return_to_done(duo))              # события гостя — основе, возврат
    assert duo.a.db.get_client(ids["ivan"]).name == want, "основа не получила итог гостя"
    with duo.as_guest():
        guest = sorted((c.id, c.name) for c in duo.gdb.list_clients())
    assert sorted((c.id, c.name) for c in duo.a.db.list_clients()) == guest, "профили основы и гостя разошлись"
    assert eventkit.names(told) == [ev.name(ev.evt_reserveJournal_tail_replaced, "crash")], eventkit.names(told)


# ── «вернуть без резерва»: момент основы — из записи моментов ───────────────

@pytest.mark.parametrize("later", ["guest", "primary"])
def test_c9_judges_by_an_acked_and_dropped_primary_decision(duo, later):
    ids = _c9_world(duo)
    duo.a.db.jrn_acked_set(duo.a.db.jrn_last_i())         # резерв подтвердил решения основы — удалены
    key = moments.canon({"id": ids["ivan"]})
    conn = duo.a.db._connection()
    assert not conn.execute("SELECT 1 FROM jrn_events WHERE t = 'clients'").fetchone(), "условие: события удалены"
    assert conn.execute("SELECT 1 FROM jrn_moments WHERE t = 'clients' AND k = ? AND col = 'name'",
                        (key,)).fetchone(), "момент решения основы потерян при подтверждении"
    if later == "guest":
        with duo.as_guest():
            g = duo.gdb._connection()
            g.execute("UPDATE jrn_events SET at = ? WHERE t = 'clients'", (FUTURE_AT,))
            g.commit()
    with duo.as_guest():
        msgs = duo.g.guest_jrn_tick()
    duo.b_to_a(duo.guest_to_b(msgs))
    want = "Иван на резерве" if later == "guest" else "Иван здесь"
    assert duo.a.db.get_client(ids["ivan"]).name == want
    assert "Ольга" in {c.name for c in duo.a.db.list_clients()}
    (d,) = duo.a.rsv_get("rsv_c9")["disputed"]
    assert d["won"] == (TAIL if later == "guest" else HOLDER), d
    told = _tail_notes(_c9_return_done(duo))
    assert eventkit.names(told) == [ev.name(ev.evt_reserveJournal_tail_replaced, "c9")], eventkit.names(told)


# ── свой хвост основы после возврата ────────────────────────────────────────

@pytest.mark.parametrize("later", ["guest", "primary"])
def test_the_own_tail_moved_here_after_the_return_goes_to_the_later_decision(duo, later):
    ids = _crash(duo, tail=_rename_ivan, guest=_guest_rename_ivan)
    if later == "primary":
        _later_tail_at(duo.a.db)
    duo.a.rsv_update("rsv_tail", at=_ago(11))             # гость хвост так и не принял — возврат не держит
    told = _tail_notes(_return_to_done(duo))
    assert not duo.a.db.jrn_tail_rows(), "хвост остался"
    want = "Иван здесь" if later == "primary" else "Иван на резерве"
    assert duo.a.db.get_client(ids["ivan"]).name == want
    assert eventkit.names(told) == [ev.name(ev.evt_reserveJournal_tail_replaced, "self")], eventkit.names(told)


# ── свой хвост гостя при возврате ему права записи ──────────────────────────

def _guest_tail_over(duo, *, base_name: str | None) -> int:
    """Гость держал эпоху и переименовал Ивана; основа взяла эпоху и назвала точку — правка
    откачена в хвост. base_name — значение в базе гостя без решения основы о нём (база собрана из
    снимка: событий по строке у гостя нет). Номер Ивана."""
    _opened(duo)
    with duo.as_guest():
        cid = next(c.id for c in duo.gdb.list_clients() if c.name == "Иван")
        duo.gdb.update_client_fields(cid, name="Иван гостя")
        m = duo.gdb.jrn_meta()
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": int(m["epoch"]) + 1, "F": int(m["acked"])})
        assert duo.gdb.jrn_tail_rows(), "подготовка: хвоста нет"
        if base_name is not None:
            with duo.gdb.jrn_aside():
                conn = duo.gdb._connection()
                conn.execute("UPDATE clients SET name = ? WHERE id = ?", (base_name, cid))
                conn.execute("DELETE FROM jrn_events WHERE t = 'clients'")
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    return cid


def test_a_guest_base_value_without_a_primary_decision_stays_and_is_told_once(duo):
    """Прежнее правило возврата права записи отдавало такую колонку хвосту; общее — держателю:
    момент его решения неизвестен."""
    cid = _guest_tail_over(duo, base_name="Иван без события")
    with duo.as_guest():
        out = duo.g.guest_jrn_in("takeover", dict(REARM))
        assert out == [("jro", {"e": 0, "rearm": True, "superseded": 1})], out
        assert duo.gdb.get_client(cid).name == "Иван без события"
        assert duo.g.guest_jrn_notes() == []
        duo.g.__dict__["_gj_notes_next"] = 0                    # и после срока повтора — пока сводка ждёт
        assert duo.g.guest_jrn_notes() == []
        notes = eventkit.queued(duo.g)
    # одна сводка событием очереди гостя, с отметкой переноса (её снимет доставка)
    assert [e.name for e in notes] == [ev.name(ev.evt_reserveJournal_tail_replaced, "rearm")], "уведомление не одно"
    assert all(e.urgency == "silent" and e.fields.get("mid") for e in notes), notes


def test_an_unconfirmed_guest_notice_comes_again_and_a_confirmed_one_does_not(duo):
    """Сводка у гостя — до подтверждения доставки: адресату не доставленная выпускается снова после
    срока повтора, а доставленная второй раз не уходит."""
    _guest_tail_over(duo, base_name="Иван без события")
    with duo.as_guest():
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert duo.g.guest_jrn_notes() == []
        first = eventkit.queued(duo.g, ev.evt_reserveJournal_tail_replaced)
        assert len(first) == 1 and duo.g.guest_jrn_notes() == [], "повтор — не чаще срока"
        assert eventkit.ack(duo.g, first[0], "failed_other")    # адресату не доставить — отметка на месте
        duo.g.__dict__["_gj_notes_next"] = 0                    # срок повтора вышел, доставка не подтверждена
        assert duo.g.guest_jrn_notes() == []
        again = eventkit.queued(duo.g, ev.evt_reserveJournal_tail_replaced)
        assert [(e.variant, e.fields) for e in again] == [(first[0].variant, first[0].fields)], \
            "неподтверждённая сводка потеряна"
        eventkit.ack(duo.g, again[0])                            # доставлено
        duo.g.__dict__["_gj_notes_next"] = 0
        assert duo.g.guest_jrn_notes() == [] and not eventkit.queued(duo.g), "доставленная сводка ушла второй раз"
        assert duo.g.rsv_get("rsv_tail_moved") == {}, "доставлена — отметка переноса осталась"


def test_a_guest_tail_without_replacements_is_one_moved_notice(duo):
    cid = _guest_tail_over(duo, base_name=None)
    with duo.as_guest():
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == [("jro", {"e": 0, "rearm": True})]
        assert duo.gdb.get_client(cid).name == "Иван гостя"
        assert duo.g.guest_jrn_notes() == []
        said = eventkit.queued(duo.g)
    # число перенесённого — событием очереди гостя, с отметкой переноса (её снимет доставка)
    assert [e.name for e in said] == [ev.name(ev.evt_reserveJournal_tail_moved, "rearm")], said
    assert said[0].fields["mid"] and said[0].urgency == "silent", said[0]


def test_the_guest_names_both_servers_from_its_state(duo):
    """У гостя имя второго сервера — общее слово; стороны спора называются по его состоянию."""
    _opened(duo)
    with duo.as_guest():
        gs = {**duo.g.guest_state(), "name": "Beta-zone", "own_name": "Alpha-home"}
        duo.mp.setattr(duo.g, "guest_state", lambda: gs)
        name, own = gs["name"], gs["own_name"]
        d = {"kind": "column", "table": "clients", "col": "name", "tail": "A", "kept": "B", "client_id": None,
             "name": "Иван", "won": TAIL}
        eventkit.take(duo.g)
        assert duo.g._tail_notes("rearm", 1, [d], 1) == []
        (note,) = eventkit.take(duo.g)
    assert note.kind == ev.evt_reserveJournal_tail_replaced and note.variant == "rearm"
    text = rm.shown(note)
    assert note.fields["peer"] == name and f"«{name}»" in text and f"«{own}»" in text, text


# ── одно уведомление на перенос ─────────────────────────────────────────────

@pytest.mark.parametrize("variant", ["crash", "c9", "self"])
def test_one_notice_per_transfer_whatever_is_replaced(mv, variant):
    rc.pair_row(mv.svc)
    rows = [{"kind": "column", "table": "clients", "col": "name", "tail": f"T{n}", "kept": f"H{n}", "client_id": None,
             "name": f"P{n}", "won": TAIL if n % 2 else HOLDER} for n in range(3)]
    eventkit.take(mv.svc)
    assert mv.svc._tail_notes(variant, 4, rows, 3) == []
    replaced = eventkit.take(mv.svc)
    assert [(n.kind, n.variant, n.role) for n in replaced] == [(ev.evt_reserveJournal_tail_replaced, variant, "admin")], \
        "сводное — не одним событием"
    assert mv.svc._tail_notes(variant, 4, [], 0) == []
    moved = eventkit.take(mv.svc)
    assert [(n.kind, n.variant, n.role, n.fields) for n in moved] == \
        [(ev.evt_reserveJournal_tail_moved, variant, "admin", {"peer": mv.svc.reserve_peer_name(), "moved": 4})], moved
    assert replaced[0].urgency == "silent" and moved[0].urgency == "silent"
    text = rm.shown(replaced[0])
    lines = text.split("\n")[1:]
    assert len(lines) == 3, text
    for n, line in enumerate(lines):                       # заменённое — первым, оставшееся — вторым
        lose, win = (f"H{n}", f"T{n}") if n % 2 else (f"T{n}", f"H{n}")
        assert line.index(lose) < line.index(win), line
    assert mv.svc._tail_notes(variant, 0, [], 0) == [] and not eventkit.take(mv.svc), "пустой перенос — без уведомления"
