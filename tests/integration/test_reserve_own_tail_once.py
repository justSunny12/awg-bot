"""Свой перенос хвоста — один раз (journal/ownmove.py; guestj_tail.py — хвост после открытия;
guestj.py — возврат права записи гостю; ownmove `reserve_tail_self` — свой хвост основы).

Снятие перенесённых записей хвоста и отметка «перенесено» ложатся той же транзакцией, что и сам
перенос; побочные действия (пиры, сроки, ключи) и сводка администратору делаются после фиксации по
отметке, а отметка снимается последней. Обрыв процесса или отказ базы в любой точке после фиксации —
в побочных действиях, в отложенных ключах, в снятии отметки — и следующий такт (и перезапуск: новая
сборка сервисов над той же базой) доделывает начатое, а не переносит хвост второй раз: строк в базе
столько же, сколько после одного переноса, сводка одна, побочные действия сделаны. Сводка гостя
живёт в отметке и после гибели процесса не теряется; доставлена — отметка снята.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: дубли профилей с живым кодом приглашения у держателя (и у второй стороны событиями его
эпохи), вторая сводка с ложными спорами; сводка, пропавшая с процессом гостя.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, names, orphans
from tests.integration.test_reserve_guest_open_tail import _layout, _reopen, _tick
from tests.integration.test_reserve_guest_rearm import REARM, _restart_guest
from tests.integration.test_reserve_guest_rearm_tail import _wait_tail
from tests.integration.test_reserve_jrn_tail_pair import _ago, _crash, _return_to_done, _tail_vera

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

_TAIL_NOTES = (ev.evt_reserveJournal_tail_moved, ev.evt_reserveJournal_tail_replaced)

# точки обрыва после фиксации переноса: побочные действия, отложенные ключи, снятие отметки
_BREAKS = ("_tail_side_effects", "jrn_keys_restore", "_own_moved_put")


class _Died(RuntimeError):
    pass


def _break(duo, mp, who, where: str) -> None:
    """Обрыв один раз в точке `where` у сервисов `who` (или у их базы)."""
    target = who.db if where.startswith("jrn_") else who
    real = getattr(target, where)
    hit = {"n": 0}

    def died(*a, **k):
        if not hit["n"]:
            hit["n"] = 1
            raise _Died(f"DUMMY: обрыв в {where}")
        return real(*a, **k)
    mp.setattr(target, where, died)


def _guest_notes(duo) -> list:
    """Сводки гостя к доставке; доставлено — подтверждение: у уведомления — его отметка (как у
    отправителя уведомлений), у события очереди гостя — исход «доставлено» (действие после доставки)."""
    with duo.as_guest():
        notes = duo.g.guest_jrn_notes()
        for n in notes:
            if n.on_sent is not None:
                n.on_sent()
        evs = eventkit.queued(duo.g)
        for e in evs:
            eventkit.ack(duo.g, e)
    return [n for n in notes + evs if n.kind in _TAIL_NOTES]


def _count(db, *want: str) -> dict:
    got = names(db)
    return {n: got.count(n) for n in want}


# ── хвост после открытия ────────────────────────────────────────────────────

@pytest.mark.parametrize("where", _BREAKS)
@pytest.mark.parametrize("then", ["tick", "restart"])
def test_the_open_tail_is_moved_once_after_a_break_past_the_commit(duo, monkeypatch, where, then):
    _layout(duo, monkeypatch, "wait")
    _reopen(duo)
    with monkeypatch.context() as m:
        _break(duo, m, duo.g, where)
        with pytest.raises(_Died):
            _tick(duo)
    if then == "restart":
        _restart_guest(duo)
    duo.clock.advance(RESEND_S + 1)
    _tick(duo)
    duo.clock.advance(RESEND_S + 1)
    _tick(duo)
    with duo.as_guest():
        assert _count(duo.gdb, "Гостевая", "Гостевая2") == {"Гостевая": 1, "Гостевая2": 1}, names(duo.gdb)
        assert orphans(duo.gdb) == []
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == [] and duo.g.rsv_get("rsv_tail") == {}
        assert not duo.g.rsv_get("rsv_qlog").get("open_tail")
    notes = _guest_notes(duo)
    assert [(n.kind, n.variant) for n in notes] == [(ev.evt_reserveJournal_tail_moved, "open")], notes
    duo.clock.advance(RESEND_S + 1)
    assert _guest_notes(duo) == [], "сводка второй раз"
    with duo.as_guest():
        assert duo.g.rsv_get("rsv_tail_moved") == {}, "отметка переноса после доставки сводки осталась"


def test_the_open_tail_summary_survives_a_guest_restart(duo, monkeypatch):
    """Сводка не доставлена (процесс гостя погиб) — новый процесс отдаёт её же, один раз (числом —
    событием в очереди гостя: она в его базе и переживает процесс)."""
    _layout(duo, monkeypatch, "wait")
    _reopen(duo)
    _tick(duo)
    with duo.as_guest():
        duo.g.guest_jrn_notes()
        assert eventkit.queued(duo.g, ev.evt_reserveJournal_tail_moved), "условие: сводка собрана"
    _restart_guest(duo)
    _tick(duo)
    notes = _guest_notes(duo)
    assert [(n.kind, n.variant) for n in notes] == [(ev.evt_reserveJournal_tail_moved, "open")], notes
    duo.clock.advance(RESEND_S + 1)
    _restart_guest(duo)
    assert _guest_notes(duo) == []


# ── возврат права записи гостю ──────────────────────────────────────────────

@pytest.mark.parametrize("where", _BREAKS)
@pytest.mark.parametrize("then", ["tick", "restart"])
def test_the_rearm_tail_is_moved_once_after_a_break_past_the_commit(duo, monkeypatch, where, then):
    _wait_tail(duo)
    with monkeypatch.context() as m:
        _break(duo, m, duo.g, where)
        with duo.as_guest(), pytest.raises(_Died):
            duo.g.guest_jrn_in("takeover", dict(REARM))
    if then == "restart":
        _restart_guest(duo)
    duo.clock.advance(RESEND_S + 1)
    with duo.as_guest():
        out = duo.g.guest_jrn_tick()
        if then == "restart":
            assert ("jro", {"e": 0, "rearm": True}) in out, out
        duo.clock.advance(RESEND_S + 1)
        duo.g.guest_jrn_tick()
        assert _count(duo.gdb, "Гостевая") == {"Гостевая": 1}, names(duo.gdb)
        assert orphans(duo.gdb) == []
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == [] and duo.g.rsv_get("rsv_tail") == {}
        assert not duo.g.rsv_get("rsv_qlog").get("rearm")
    notes = _guest_notes(duo)
    assert [(n.kind, n.variant) for n in notes] == [(ev.evt_reserveJournal_tail_moved, "rearm")], notes
    duo.clock.advance(RESEND_S + 1)
    assert _guest_notes(duo) == [], "сводка второй раз"


# ── свой хвост основы ───────────────────────────────────────────────────────

@pytest.mark.parametrize("where", _BREAKS)
@pytest.mark.parametrize("then", ["tick", "restart"])
def test_the_primarys_own_tail_is_moved_once_after_a_break_past_the_commit(duo, monkeypatch, fake_awg, where, then):
    duo.fake = fake_awg
    _crash(duo, tail=_tail_vera, guest=lambda db, i: None)
    duo.a.rsv_update("rsv_tail", at=_ago(11))
    duo.fake.peers.pop("DUMMY-pub-vera", None)
    with monkeypatch.context() as m:
        _break(duo, m, duo.a, where)
        with pytest.raises(_Died):
            _return_to_done(duo)
    if then == "restart":
        from awgbot.domain.services import Services
        a = Services(duo.a.db)
        for key in ("reserve_keep_store",):
            monkeypatch.setattr(a, key, getattr(duo.a, key))
        duo.a = a
    notes: list = []
    for _ in range(3):
        duo.a.__dict__.pop("_tail_self_next", None)
        for act in duo.a.reserve_tail_settle():
            if act[0] == "notify":
                notes += act[1]
                for n in act[1]:                                  # доставлено — подтверждение, как у отправителя
                    if n.on_sent is not None:
                        n.on_sent()
        for e in eventkit.queued(duo.a):                          # событие сводки — доставлено
            if e.kind in _TAIL_NOTES:
                notes.append(e)
                eventkit.ack(duo.a, e)
    assert _count(duo.a.db, "Вера") == {"Вера": 1}, names(duo.a.db)
    assert orphans(duo.a.db) == []
    assert duo.a.db.jrn_tail_rows(("wait", "hold")) == [] and duo.a.rsv_get("rsv_tail") == {}
    assert duo.a.rsv_get("rsv_tail_moved") == {}, "отметка переноса осталась"
    assert "DUMMY-pub-vera" in duo.fake.peers, "пир перенесённого устройства не поставлен"
    tails = [n for n in notes if n.kind in _TAIL_NOTES]
    assert [(n.kind, n.variant) for n in tails] == [(ev.evt_reserveJournal_tail_moved, "self")], tails
