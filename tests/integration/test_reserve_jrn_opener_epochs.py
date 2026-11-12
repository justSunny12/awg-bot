"""Открытие по журналу и эпохи двух хранилищ (util/rsvjrn/opener.py): правило «на каждый номер после
снимка главная эпоха, начавшаяся не позже него» не меняет того, что уже собиралось верно, и
разводит то, что собиралось неверно.

Верные раскладки — база гостя, строка эпохи, журнал и счётчик номеров ровно те же, что собрала бы
сборка без правила (сверка двух баз из одних хранилищ), и числа открытия те же:

- гость держит эпоху, основа молчит, резерв перезагрузился (хранилище по F, на диске E с F + 1);
- гость уступил эпоху основе (по её `jstale` и по пробе кворума), её событий у резерва нет;
- возврат права записи после событий основы большей эпохи, сегмент новой эпохи на диске;
- возврат права записи без событий основы, обрыв до сегмента эпохи;
- «вернуть без резерва»: правки гостя перенесены основой и вошли в её снимок (номер снимка не меньше
  последнего номера гостя).

Неверные раскладки — у резерва события основы большей эпохи после точки гостя (уступка с её
событиями, обрыв возврата права записи до сегмента эпохи, доставка при живом журнале гостя) и
события основы меньшей эпохи после начала эпохи гостя: правки гостя не пропускаются и не ложатся на
чужие строки; хвост гостя — в `jrn_tail` к переносу, хвост основы в базу не идёт; числа открытия.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки людей на резерве пропадают после его перезагрузки без следа (`lost = 0`), их
остаток ложится поверх чужой истории — подписка и квота профиля, которого нет, — и уходит основе как
решения гостя; или верная прежде база собирается иначе, и перезагрузка резерва меняет данные.
"""
from __future__ import annotations

import pytest

from awgbot.util.rsvjrn import event
from awgbot.util.rsvjrn.segments import Store
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import checked
from tests.integration._reserve_open_layouts import (disk, duo, follow, gcreate, names, orphans, reopen, rounds,
                                                      to_keep, unchanged)
from tests.integration.test_reserve_guest_rearm import REARM
from tests.integration.test_reserve_guest_rearm_numbers import _rearm, _shrinking_tail

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"


def _served(duo, *guest: str) -> tuple[int, int]:
    """Основа: «Иван» у резерва; аварийное открытие, правки гостя на его диске. (эпоха, точка) гостя."""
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


def _check_unchanged(duo, monkeypatch):
    """Перезагрузка резерва: сборка та же, что прежде; гость открыт ею."""
    res = unchanged(duo, monkeypatch)
    again = reopen(duo)
    assert again == res, f"открытие гостем — не та сборка: {again} ≠ {res}"
    return res


# ── верные раскладки: как прежде ───────────────────────────────────────────

def test_a_guest_holding_its_epoch_reopens_as_before(duo, monkeypatch):
    g_e, fork = _served(duo, "Гостевая", "Гостевая2")
    res = _check_unchanged(duo, monkeypatch)
    assert (res.epoch, res.fork, res.guest_events) == (g_e, fork, 8), res
    assert {"Гостевая", "Гостевая2"} <= set(names(duo.gdb))


@pytest.mark.parametrize("how", ["wait", "hold"])
def test_a_yield_without_primary_events_at_the_reserve_reopens_as_before(duo, monkeypatch, how):
    g_e, fork = _served(duo, "Гостевая")
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")                                           # резерву не ушло: он обслуживает
    duo.b.reserve_keep_mine_in({"line": duo.line, "e": g_e + 1})
    with duo.as_guest():
        if how == "wait":
            duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
        else:
            duo.g.reserve_quorum_adopt(g_e + 1, "DUMMY-voter")
    res = _check_unchanged(duo, monkeypatch)
    assert (res.epoch, res.fork, res.guest_events) == (g_e + 2, fork, 4), res


def _base_epoch_events(duo, g_e: int, fork: int) -> None:
    """Основа взяла эпоху после гостя, сделала «Пётр»; её события — у резерва и у гостя (он уступил)."""
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
    duo.b_to_guest(to_keep(duo, fork, g_e + 1))


def test_a_rearm_with_its_epoch_segment_reopens_as_before(duo, monkeypatch):
    g_e, fork = _served(duo, "Гостевая")
    _base_epoch_events(duo, g_e, fork)
    with duo.as_guest():
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    _rearm(duo)
    gcreate(duo, "После")
    with duo.as_guest():
        duo.g.guest_jrn_tick()
        was = names(duo.gdb)
    res = _check_unchanged(duo, monkeypatch)
    assert names(duo.gdb) == was and res.fork == duo.a.db.jrn_last_i(), res


def test_a_rearm_broken_before_its_segment_without_primary_events_reopens_as_before(duo, monkeypatch):
    _shrinking_tail(duo)

    def died(*_a, **_k):
        raise RuntimeError("DUMMY: пропало питание")
    with monkeypatch.context() as m:
        m.setattr(Store, "put_epoch", died)
        with duo.as_guest(), pytest.raises(RuntimeError):
            duo.g.guest_jrn_in("takeover", dict(REARM))
    _check_unchanged(duo, monkeypatch)
    assert "Гостевая" in names(duo.gdb)


@pytest.mark.parametrize("later", ["ge"])
def test_guest_edits_already_in_the_primary_snapshot_reopen_as_before(duo, monkeypatch, later):
    """«Вернуть без резерва»: правки гостя основа перенесла хвостом, затем снимок, затем снова авария.
    Номер снимка не меньше последнего номера гостя — все его записи в снимке. Номер снимка меньше
    последнего номера гостя — метка снимка о перенесённом (test_reserve_jrn_moved_mark)."""
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    follow(duo)
    gcreate(duo, "Гость1")
    rounds(duo)
    with duo.as_guest():
        g_e = int(duo.gdb.jrn_meta()["epoch"])
        duo.gdb.update_client_fields(cid, name="Иван гостя 1")
        duo.gdb.update_client_fields(cid, name="Иван гостя 2")
        if later == "ge":
            duo.gdb.create_client("Гость2", 1, _START, _FUTURE, "INV-DUMMY-G2")
        duo.g.guest_jrn_tick()
    a = duo.a.db.jrn_meta()
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: вернуть без резерва", fork_i=int(a["applied"]))
    duo.a.reserve_c9_arm(g_e)
    duo.a.db.update_client_fields(cid, name="Иван основы")
    if later == "ge":
        duo.edit("Пётр")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    st = Store(duo.tmp / "gvar" / "jrn", epoch_cut=True)
    recs = st.events(after=int(duo.a.rsv_get("rsv_c9")["upto"]), epoch=g_e)
    duo.a.reserve_jrn_in("jev", checked("jev", {"line": duo.line, "e": g_e, "from": event.head(recs[0]).n,
                                                "n": len(recs), "blob": b"".join(recs).hex()}))
    built = duo.snapshot()
    assert (built["jrn"]["i"] >= disk(duo)[-1][1]) == (later == "ge"), "условие: номер снимка и гостя"
    unchanged(duo, monkeypatch)


# ── неверные прежде раскладки ─────────────────────────────────────────────

def _yield_with_primary_events(duo, how: str) -> tuple[int, int]:
    """Гость сделал «Гостевая» и «Гостевая2», основа взяла эпоху и сделала «Пётр»; её события у резерва
    и гость их применил (уступка по `jstale` или по пробе кворума). (эпоха, точка) гостя до уступки."""
    g_e, fork = _served(duo, "Гостевая", "Гостевая2")
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")
    with duo.as_guest():
        if how == "wait":
            duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
        else:
            duo.g.reserve_quorum_adopt(g_e + 1, "DUMMY-voter")
    duo.b_to_guest(to_keep(duo, fork, g_e + 1))
    return g_e, fork


def _tail_opened(duo, res, *, fork: int, n: int, epoch: int) -> None:
    """Открытие с хвостом гостя: правок гостя в базе ещё нет, чужие строки целы, хвост — к переносу."""
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        tail = duo.gdb.jrn_tail_rows(("open",))
        assert (res.guest_tail, res.guest_events, res.fork, res.epoch) == (n, 0, fork, epoch), res
        assert (m["holder"], m["role"], int(m["epoch"])) == ("self", "holder", epoch), m
        assert int(m["fork_i"]) == int(m["applied"]) == int(m["acked"]) == fork, m
        assert duo.gdb.jrn_last_i() == fork, "счётчик номеров — не на точке: перенесённое ляжет не с точки + 1"
        assert len(tail) == n and all(ev.e < epoch for ev in tail), tail
        assert orphans(duo.gdb) == [], "правки гостя легли на чужие номера"
        assert names(duo.gdb) == names(duo.a.db), "база гостя до переноса — не история основы"
        mark = duo.g.rsv_get("rsv_tail")
        assert mark.get("open") is True and mark["e"] == max(ev.e for ev in tail), mark


@pytest.mark.parametrize("how", ["wait", "hold"])
def test_a_yield_with_primary_events_at_the_reserve_opens_the_guest_edits_as_its_tail(duo, how):
    g_e, fork = _yield_with_primary_events(duo, how)
    res = reopen(duo)
    _tail_opened(duo, res, fork=duo.a.db.jrn_last_i(), n=8, epoch=g_e + 2)
    with duo.as_guest():
        assert duo.g.rsv_get("rsv_tail")["F"] == fork


def test_a_rearm_broken_before_its_segment_after_primary_events_opens_the_guest_edits_as_its_tail(duo, monkeypatch):
    g_e, fork = _served(duo, "Гостевая")
    _base_epoch_events(duo, g_e, fork)
    with duo.as_guest():
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())

    def died(*_a, **_k):
        raise RuntimeError("DUMMY: пропало питание")
    duo.mp.setattr(duo.b, "reserve_peer_seen", lambda: "down")
    duo.b.reserve_guest_rearm_take()
    with monkeypatch.context() as m:
        m.setattr(Store, "put_epoch", died)
        with duo.as_guest(), pytest.raises(RuntimeError):
            duo.g.guest_jrn_in("takeover", dict(REARM))
    res = reopen(duo)
    assert res.guest_tail == 4 and "Гостевая" not in names(duo.gdb), res
    _tail_opened(duo, res, fork=duo.a.db.jrn_last_i(), n=4, epoch=res.epoch)


def test_primary_events_of_a_greater_epoch_beside_a_live_guest_journal_open_it_as_a_tail(duo):
    g_e, fork = _served(duo, "Гостевая", "Гостевая2")
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY", epoch=g_e + 1)
    duo.edit("Пётр")
    evs = duo.a.db.jrn_events_after(fork, 100, epoch=g_e + 1)
    duo.b_keep.append_events([event.seal_event(duo.a.reserve_k(), duo.line, ev) for ev in evs])
    res = reopen(duo)
    _tail_opened(duo, res, fork=evs[-1].i, n=8, epoch=g_e + 2)


def test_primary_events_of_a_lower_epoch_after_the_guest_epoch_began_are_its_tail_not_history(duo):
    """Основа лежала весь переезд и вернулась держателем прежней эпохи, резерв уже перезагружен, а её
    события у него: они после начала эпохи гостя — её хвост, в базу гостя не идут; правки гостя
    ложатся на историю до них, держатель — гость своей эпохой. Приём резерва такие события теперь
    отвергает (журнал гостя на диске — test_reserve_jrn_guest_disk_epoch.py): раскладка — записью в
    хранилище, как у резерва, принявшего их прежде."""
    g_e, fork = _served(duo, "Гостевая", "Гостевая2")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    duo.edit("Пётр")
    evs = duo.a.db.jrn_events_after(fork, 100, epoch=int(duo.a.db.jrn_meta()["epoch"]))
    duo.b_keep.append_events([event.seal_event(duo.a.reserve_k(), duo.line, ev) for ev in evs])
    base_last = duo.a.db.jrn_last_i()
    assert [event.head(r).n for r in duo.b_keep.events(after=fork)] == list(range(fork + 1, base_last + 1)), \
        "условие: события основы прежней эпохи у резерва"
    res = duo.open_guest(button=False)
    assert (res.base_tail, res.guest_tail, res.fork, res.epoch) == (base_last - fork, 0, fork, g_e), res
    assert res.guest_events == 8, res
    with duo.as_guest():
        assert {"Гостевая", "Гостевая2"} <= set(names(duo.gdb)) and "Пётр" not in names(duo.gdb)
        assert orphans(duo.gdb) == []
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == []


# ── разрыв журнала гостя — числом ───────────────────────────────────────────

def test_a_gap_in_the_guest_journal_is_counted_not_silent(services, tmp_path, monkeypatch):
    """Запись журнала гостя не под `K` (порча, чужой ключ): записи с неё не берутся, как прежде, а их
    число — в итоге открытия; без разрыва — ноль."""
    import os
    from tests.integration.test_reserve_jrn_opener import World, _guest_edits
    w = World(services, tmp_path)
    w.edit("Иван")
    rep, marks = w.snapshot()
    first, _res = w.open(rep, marks, name="first.db")
    gevs = _guest_edits(first, monkeypatch, n=2)
    assert len(gevs) > 2, "условие: несколько записей гостя"
    w.mine.append_events([event.seal_event(os.urandom(32) if j == 1 else w.k, w.line, x) for j, x in enumerate(gevs)])
    _path, res = w.open(rep, marks, name="again.db")
    assert (res.guest_events, res.guest_gap_n) == (1, len(gevs) - 1), res
    assert (res.gap, res.gap_n, res.guest_tail, res.base_tail) == (0, 0, 0, 0), res


def test_without_a_gap_the_guest_gap_is_zero(services, tmp_path, monkeypatch):
    from tests.integration.test_reserve_jrn_opener import World, _guest_edits
    w = World(services, tmp_path)
    w.edit("Иван")
    rep, marks = w.snapshot()
    first, _res = w.open(rep, marks, name="first.db")
    gevs = _guest_edits(first, monkeypatch, n=2)
    w.mine.append_events([event.seal_event(w.k, w.line, x) for x in gevs])
    _path, res = w.open(rep, marks, name="again.db")
    assert (res.guest_events, res.guest_gap_n) == (len(gevs), 0), res
