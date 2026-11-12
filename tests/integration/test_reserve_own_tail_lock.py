"""Свой перенос хвоста и снятие хвоста — под одним замком процесса, снятие — по состоянию и номерам
перенесённого (journal/ownmove.py: LOCK, `_own_move`, `_tail_answered`; infra/db/jrntail.py:
`jrn_tail_drop_in`).

Такт журнала гостя и разбор слов канала идут разными нитями, и оба доходят до переноса своего хвоста
(повтор возврата права записи по сроку и повторное слово администратора резерва). Вторая нить ждёт
замка, пока первая переносит, и потом видит, что переносить нечего: перенос один. Хвост уступки,
положенный рядом, пока перенос доделывается (уступка эпохи по слову основы в эту минуту), цел: снятие
перенесённого не трогает записей другого состояния и других номеров.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: два переноса одного хвоста (дубли профилей с живым кодом приглашения); хвост уступки,
стёртый снятием всей таблицы, — правки гостя пропадают молча.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.reserve.journal import ownmove
from awgbot.common import config
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, gcreate, names
from tests.integration.test_reserve_guest_open_tail_yield import _opened_with_tail
from tests.integration.test_reserve_guest_rearm import REARM
from tests.integration.test_reserve_guest_rearm_tail import _wait_tail

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

_WAIT = 10                              # предел ожидания события нити — страховка от зависания теста


class _Watched:
    """Замок процесса с отметкой «вторая нить ждёт его»."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.contended = threading.Event()

    def __enter__(self):
        if not self._lock.acquire(blocking=False):
            self.contended.set()
            self._lock.acquire()
        return self

    def __exit__(self, *_a) -> None:
        self._lock.release()


def test_two_threads_reaching_the_rearm_move_make_one_move(duo, monkeypatch):
    _wait_tail(duo)
    lock = _Watched()
    monkeypatch.setattr(ownmove, "LOCK", lock)
    inside, go = threading.Event(), threading.Event()
    calls = {"n": 0}
    real = duo.gdb.jrn_rebase

    def paused(evs, before_commit=None, **kw):
        calls["n"] += 1

        def hold(conn, rpt):
            before_commit(conn, rpt)
            inside.set()
            assert go.wait(_WAIT), "основная нить не отпустила перенос"
        return real(evs, before_commit=hold, **kw)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", paused)
    errors: list[BaseException] = []

    def word() -> None:
        try:
            duo.g.guest_jrn_in("takeover", dict(REARM))
        except BaseException as e:                         # noqa: BLE001 — в основную нить
            errors.append(e)
    old = config.GUEST
    config.GUEST = True
    try:
        first = threading.Thread(target=word)
        first.start()
        assert inside.wait(_WAIT), "первая нить не дошла до переноса"
        second = threading.Thread(target=word)
        second.start()
        assert lock.contended.wait(_WAIT), "вторая нить не ждёт замка переноса"
        go.set()
        first.join(_WAIT)
        second.join(_WAIT)
    finally:
        go.set()
        config.GUEST = old
    assert not errors, errors
    assert calls["n"] == 1, "перенос одного хвоста — дважды"
    with duo.as_guest():
        assert names(duo.gdb).count("Гостевая") == 1, names(duo.gdb)
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == []


def test_a_yield_tail_laid_while_the_open_move_finishes_survives(duo, monkeypatch):
    """Хвост из открытия перенесён, побочные действия ещё идут — и тут основа взяла эпоху: свои события
    гостя (и перенесённые) — его хвостом уступки по её точке. Доделка переноса его не снимает, и он
    уходит основе."""
    opened = _opened_with_tail(duo, "Гостевая")
    gcreate(duo, "Поздняя")
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=opened + 1)
    fork = int(duo.a.db.jrn_meta()["fork_i"])
    real = duo.g._tail_side_effects
    hit = {"n": 0}

    def yield_now(*a, **k):
        real(*a, **k)
        if not hit["n"]:
            hit["n"] = 1
            duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": opened + 1, "F": fork})
    monkeypatch.setattr(duo.g, "_tail_side_effects", yield_now)
    with duo.as_guest():
        out = duo.g.guest_jrn_tick()
        assert hit["n"] == 1, "условие: уступка не пришлась на доделку переноса"
        tail = duo.gdb.jrn_tail_rows()
        assert tail and all(ev.e == opened for ev in tail), tail
        mark = duo.g.rsv_get("rsv_tail")
        assert (int(mark.get("e") or 0), int(mark.get("F") or 0)) == (opened, fork) and not mark.get("open"), mark
        assert duo.g.rsv_get("rsv_tail_moved") == {} or all(m.get("fx") for m in duo.g.rsv_get("rsv_tail_moved")["moves"])
    jtail = [b for k, b in out if k == "jtail"]
    assert jtail and all(b["F"] == fork for b in jtail), f"хвост уступки основе не ушёл: {out}"
    duo.b_to_guest(duo.a_to_b(duo.b_to_a(duo.guest_to_b(out))))
    got = names(duo.a.db)
    assert got.count("Гостевая") == 1 and got.count("Поздняя") == 1, got
