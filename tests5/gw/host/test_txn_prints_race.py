"""Отпечатки в фактах такта, когда запись обхода и правка транзакцией совпали во времени, и исходы транзакций, где
прежний отпечаток верен или «не узнать» обязательно.

Цена ошибки: запись обхода, проверившая «транзакций не было» или прочитавшая записанное вне замка записи базы,
ложится поверх отпечатка, который транзакция успела записать между ними, — сервер шлёт документ ещё раз; обход
чужого потока, записанный этим, пишет промежуточный конфиг; «не узнать» там, где линк не трогали, — лишний документ;
исполненный откат с неубранным журналом при прежнем отпечатке — сервер считает доехавшим откаченное.
"""
from __future__ import annotations

import dataclasses
import sqlite3
import threading
from typing import Any

import pytest

from awgbot.agent.gw.host.lock import ApplyLock
from awgbot.agent.gw.host.store import Store, WriteFailed
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.wire.gwchan import prints

from ._make import LINK_MOVED, Scene, env_put, link_conf, refusal
from .test_txn_prints import NEW_ADMIN, _BusyBegin, _pending, _seen, _tick, _ticked

TXN_PRINT = "0123456789abcdef"


def _lock(st: Any) -> ApplyLock:
    return st.api._rs.lock


def _txn_print(st: Any, store: Store) -> threading.Thread:
    """Транзакция применения в другом потоке: под замком применения правит отпечаток линка. Ответ — её поток, когда
    исход ясен: она либо встала за замком записи базы (проба без ожидания отказала — дальше ждёт как обычно), либо
    уже закоммитила."""
    path = st.kernel.conn().execute("PRAGMA database_list").fetchone()[2]
    settled = threading.Event()

    def txn() -> None:
        _lock(st).acquire()
        try:
            probe = sqlite3.connect(path, timeout=0)
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.rollback()
            except sqlite3.OperationalError:
                settled.set()                             # замок записи занят — встала за ним
            finally:
                probe.close()
            store.seen_change(lambda s: dataclasses.replace(
                s, plumbing=dataclasses.replace(s.plumbing, link_print=TXN_PRINT)))
        finally:
            _lock(st).release()
            settled.set()                                 # закоммитила (или отказала) — тоже исход
    t = threading.Thread(target=txn)
    t.start()
    assert settled.wait(10), "транзакция не дошла до замка записи"     # предел провала, а не ожидание успеха
    return t


def test_a_transaction_print_written_while_a_kept_walk_is_written_survives(tmp_path, monkeypatch):
    """Обход неспокойный (замок брался): записанное читается под замком записи базы — транзакция, дописавшая свой
    отпечаток посреди записи обхода, встаёт за ней и правит поверх, а не теряется."""
    st, _ = _ticked(tmp_path)
    walk = st.api.probe()
    _lock(st).acquire()
    _lock(st).release()
    real = Store.alive
    box: list[threading.Thread] = []

    def alive(self: Store) -> Any:
        if not box:
            box.append(_txn_print(st, self))
        return real(self)
    monkeypatch.setattr(Store, "alive", alive)
    st.api.observed(walk)
    monkeypatch.undo()
    box[0].join(10)
    assert _seen(st).link_print == TXN_PRINT, "отпечаток транзакции затёрт записанным до неё"


def test_a_transaction_after_a_calm_check_is_not_overwritten_by_the_walk(tmp_path, monkeypatch):
    """Обход спокойный: транзакция взяла замок сразу после проверки — её правка обязана лечь после записи обхода."""
    st, _ = _ticked(tmp_path)
    walk = st.api.probe()
    real = ApplyLock.calm
    box: list[threading.Thread] = []

    def calm(self: ApplyLock, mark: int | None) -> bool:
        got = real(self, mark)
        if not box:
            box.append(_txn_print(st, st.api._facts._store))
        return got
    monkeypatch.setattr(ApplyLock, "calm", calm)
    st.api.observed(walk)
    monkeypatch.undo()
    box[0].join(10)
    assert _seen(st).link_print == TXN_PRINT, "отпечаток транзакции затёрт обходом"


def test_a_busy_write_lock_on_the_facts_leaves_the_thread_able_to_commit(tmp_path, monkeypatch):
    """Запись фактов обхода берёт замок записи с первой строки; занят — отказ, а следующий такт коммитит как прежде."""
    st, scene = _ticked(tmp_path)
    real = st.kernel.conn
    monkeypatch.setattr(st.kernel, "conn", lambda: _BusyBegin(real()))
    walk = st.api.probe()
    with pytest.raises(WriteBusy):
        st.api.observed(walk)
    monkeypatch.undo()
    scene.link_text = LINK_MOVED
    _tick(st)
    assert _seen(st).link_print == prints.link_print(LINK_MOVED), "после отказа замка базы поток не коммитит"


def test_a_walk_of_another_thread_keeps_the_written_prints(tmp_path):
    """У записи нет отметки своего потока (обход шёл в другом) — когда начат обход, не узнать: записанное остаётся."""
    st, scene = _ticked(tmp_path)
    before = _seen(st).link_print
    scene.link_text = LINK_MOVED
    box: dict[str, Any] = {}
    t = threading.Thread(target=lambda: box.setdefault("walk", st.api.probe()))
    t.start()
    t.join(10)
    st.api.observed(box["walk"])
    assert _seen(st).link_print == before


def test_a_link_left_untouched_with_no_conf_before_keeps_the_empty_print(tmp_path):
    """Конфига линка не было, а скрипт с новым не запускался (служба хоста отвергла, конфиг не записать) — «конфига
    нет» по-прежнему правда."""
    for why in ("link_not_run", "link_write"):
        scene = Scene()
        scene.link_text = None
        st, _ = _ticked(tmp_path / why, scene)
        assert _seen(st).link_print == ""
        text = LINK_MOVED
        if why == "link_not_run":
            scene.link_runs.append(refusal("link.gw_link_apply", "invalid", "conf", ""))
        else:                                             # разбор документа берёт, строки службы хоста — нет
            text = LINK_MOVED.replace("[Peer]", "Comment = " + "a" * 2000 + "\n[Peer]", 1)
        got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(text))
        assert (got.state, got.why) == ("failed", why), got
        assert _seen(st).link_print == "", why


def test_an_executed_revert_with_a_journal_left_makes_the_uplink_print_unknown(tmp_path, monkeypatch):
    """Откат исполнен, а журнал не убрался (база не приняла): откат отложен, но прежний уже стоит."""
    st, _ = _pending(tmp_path)

    def refuse(self: Store) -> None:
        raise WriteFailed("database or disk is full")
    monkeypatch.setattr(Store, "journal_drop", refuse)
    assert st.api.uplink_recover() is None
    monkeypatch.undo()
    assert _seen(st).uplink_print is None, "откат прошёл, а в фактах отпечаток нового"
