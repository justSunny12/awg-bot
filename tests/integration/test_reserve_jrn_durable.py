"""Журнал данных пары: «сначала на диск, потом паре» (`jrn_durable`) и слово администратору, когда у
резерва событий этого сервера больше, чем в его базе.

Мир — tests/integration/_reserve_jrn_duo.py (основа «Alpha» и резерв «Beta» на своих базах, канал —
прямой вызов разбора у второй стороны). Порядок «прочитано → коммит под `synchronous = FULL` → отдано»
проверяется по трассе соединения базы и по журналу вызовов: сам сброс на диск в тесте не увидеть.

Цена ошибки: событие, ушедшее резерву раньше, чем на диск основы, после пропажи питания есть у
резерва и нет у основы — основа шлёт снимок со сбросом, резерв своё снимает, и решение (заведённое
устройство с выданным конфигом, продление) пропадает у обоих молча; подтверждение применённого раньше
диска — отправитель считает доставленным то, что получатель потерял; барьер в простое — запись на
диск каждую секунду без единой правки; слово о не вернувшихся изменениях, повторённое на каждую
сессию пары, — администратор перестаёт его читать.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.domain.services import Services
from awgbot.infra.db import Database
from awgbot.proto import events as ev

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo, sends

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch):
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _sql(db) -> list[str]:
    """Трасса соединения базы: что исполнено с этого места, по порядку."""
    seen: list[str] = []
    db._connection().set_trace_callback(lambda q: seen.append(" ".join(str(q).split())))
    return seen


def _pos(seen: list[str], head: str, after: int = 0) -> int:
    return next((i for i in range(after, len(seen)) if seen[i].startswith(head)), -1)


def _barriers(services, monkeypatch) -> list[int]:
    """Журнал барьеров: на каждый вызов — последний номер события базы в этот момент."""
    calls: list[int] = []
    real = services.db.jrn_durable

    def spy() -> None:
        calls.append(services.db.jrn_last_i())
        real()

    monkeypatch.setattr(services.db, "jrn_durable", spy)
    return calls


# ── сам барьер ────────────────────────────────────────────────────────────────

def test_the_barrier_is_one_commit_under_full_sync_and_the_base_is_back_to_normal(duo):
    seen = _sql(duo.a.db)
    duo.a.db.jrn_durable()
    full = _pos(seen, "PRAGMA synchronous = FULL")
    write = _pos(seen, "UPDATE jrn_meta SET id = id", full)
    commit = _pos(seen, "COMMIT", write)
    normal = _pos(seen, "PRAGMA synchronous = NORMAL", commit)
    assert -1 < full < write < commit < normal, seen
    assert [q for q in seen if q.startswith("COMMIT")] == ["COMMIT"], "барьер — не одна транзакция"
    assert duo.a.db._connection().execute("PRAGMA synchronous").fetchone()[0] == 1, "база осталась под FULL"


def test_the_barrier_changes_nothing_in_the_line_state(duo):
    duo.journal_on()
    duo.edit("Иван")
    before = (duo.a.db.jrn_meta(), duo.a.db.jrn_last_i())
    duo.a.db.jrn_durable()
    assert (duo.a.db.jrn_meta(), duo.a.db.jrn_last_i()) == before


# ── события: прочитать → на диск → отдать ─────────────────────────────────────

def test_events_reach_the_disk_before_they_are_handed_to_the_pair(duo, monkeypatch):
    duo.journal_on()
    calls = _barriers(duo.a, monkeypatch)
    duo.edit("Иван")
    last = duo.a.db.jrn_last_i()
    seen = _sql(duo.a.db)
    acts = duo.a.reserve_jrn_tick()
    jev = sends(acts, "jev")
    assert jev and jev[0][1]["from"] + jev[0][1]["n"] - 1 == last, acts
    assert calls == [last], "барьер перед отправкой — ровно один и после чтения событий"
    read = _pos(seen, "SELECT")
    assert -1 < read < _pos(seen, "PRAGMA synchronous = FULL"), "барьер раньше чтения событий"


def test_an_idle_tick_does_not_touch_the_disk(duo, monkeypatch):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    calls = _barriers(duo.a, monkeypatch)
    for _ in range(3):
        assert sends(duo.a.reserve_jrn_tick(), "jev") == []
    assert calls == [], "барьер без единого события к отправке"


def test_the_flush_at_the_epoch_handover_goes_through_the_same_barrier(duo, monkeypatch):
    duo.journal_on()
    duo.edit("Иван")
    calls = _barriers(duo.a, monkeypatch)
    acts = duo.a.reserve_jrn_flush()
    assert sends(acts, "jev") and calls == [duo.a.db.jrn_last_i()], (acts, calls)


def test_a_failed_barrier_sends_nothing(duo, monkeypatch):
    """Диск отказал: событие не уходит и «отправлено» не сдвигается — следующий такт повторит."""
    duo.journal_on()
    duo.edit("Иван")
    sent = int(duo.a._jrn_sess().get("sent") or 0)

    def broken() -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(duo.a.db, "jrn_durable", broken)
    with pytest.raises(sqlite3.OperationalError):
        duo.a.reserve_jrn_tick()
    assert int(duo.a._jrn_sess().get("sent") or 0) == sent, "событие сочтено отправленным без барьера"


# ── снимок и подтверждение ────────────────────────────────────────────────────

def test_the_snapshot_reaches_the_disk_before_it_leaves(duo, monkeypatch):
    from awgbot.agent.reserve.package import package as pkg
    duo.journal_on()
    duo.edit("Иван")
    order: list[str] = []
    real_read = pkg.pkgbot.replica_marked
    real = duo.a.db.jrn_durable
    monkeypatch.setattr(pkg.pkgbot, "replica_marked", lambda path: (order.append("read"), real_read(path))[1])
    monkeypatch.setattr(duo.a.db, "jrn_durable", lambda: (order.append("disk"), real())[1])
    duo.a.reserve_pkg_mark()
    built = duo.snapshot()
    assert built and order[:2] == ["read", "disk"], order


# ── у резерва событий больше, чем в базе основы ───────────────────────────────

def _older_base(duo, tmp_path) -> tuple[Database, Services, int]:
    """Основа поднялась на копии базы без последних транзакций; у резерва они есть."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    old = str(tmp_path / "old.db")
    dst = sqlite3.connect(old)
    duo.a.db._connection().backup(dst)
    dst.close()
    duo.edit("Пётр")
    duo.edit("Вера")
    duo.tick()
    acked = int(duo.b.rsv_get("rsv_jrn_in")["last"])
    db2 = Database(old)
    db2.init_schema()
    a2 = Services(db2)
    duo.a = a2
    duo.mp.setattr(a2, "reserve_keep_store", lambda: duo.a_keep)
    return db2, a2, acked


def test_changes_the_reserve_has_and_the_base_lost_are_told_once_with_their_number(duo, tmp_path):
    db2, a2, acked = _older_base(duo, tmp_path)
    try:
        mine = a2.db.jrn_last_i()
        assert mine < acked
        duo.session()
        told = eventkit.queued(a2, ev.evt_reserveJournal_own_changes_lost)
        assert len(told) == 1 and told[0].fields["lost"] == acked - mine, told
        assert told[0].fields["peer"] == a2.reserve_peer_name()
        duo.session()                                      # новая сессия до снимка — то же расхождение
        assert len(eventkit.queued(a2, ev.evt_reserveJournal_own_changes_lost)) == 1, "сказано на каждую сессию"
    finally:
        db2.close()


def test_a_reconcile_without_a_gap_says_nothing(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.session()
    duo.a.reserve_jrn_tick()
    assert eventkit.queued(duo.a, ev.evt_reserveJournal_own_changes_lost) == []
