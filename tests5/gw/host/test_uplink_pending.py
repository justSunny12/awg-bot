"""Чтение «журнал отката аплинка стоит» (`gw.host.uplink_pending()`): по нему `gw.cfg` решает, можно ли сравнивать
стоящий аплинк с вопросом и документом.

Цена ошибки: журнал стоит, а чтение говорит «нет» — новый конфиг, который откат вот-вот уберёт, сравнивается как
стоящий («то же», вопрос снят «правкой руками»); журнала нет, а чтение говорит «да» — раздел аплинка не сравнивается
никогда; чтение базы каждым тактом — лишний запрос к базе каждые несколько минут при единственном её писателе.
"""
from __future__ import annotations

from awgbot.agent.gw.host.store import Journal, Store, WriteFailed

from ._make import Scene, host_stand, refusal, restart, uplink_conf


def _deferred(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.append(refusal("link.gw_uplink_end", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "revert_pending"
    return st, scene


def test_the_journal_of_a_deferred_revert_stands_until_the_rollback(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.append(refusal("link.gw_uplink_end", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_pending() is False
    assert st.api.uplink_put(uplink_conf()).state == "revert_pending"
    assert st.api.uplink_pending() is True
    assert st.api.uplink_recover() is not None
    assert st.api.uplink_pending() is False


def test_a_reverted_transaction_leaves_no_journal(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "reverted"
    assert st.api.uplink_pending() is False


def test_the_journal_left_before_a_restart_is_seen_after_it(tmp_path):
    st, scene = _deferred(tmp_path)
    st = restart(st, scene)
    assert st.api.uplink_pending() is True
    assert st.api.uplink_recover() is not None
    assert st.api.uplink_pending() is False


def test_a_journal_that_did_not_leave_the_database_still_stands(tmp_path, monkeypatch):
    st, _ = _deferred(tmp_path)

    def refuse(self: Store) -> None:
        raise WriteFailed("database or disk is full")
    monkeypatch.setattr(Store, "journal_drop", refuse)
    assert st.api.uplink_recover() is None
    monkeypatch.undo()
    assert st.api.uplink_pending() is True


def test_a_journal_that_did_not_enter_the_database_is_not_seen(tmp_path, monkeypatch):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    st, _ = host_stand(tmp_path, scene)

    def refuse(self: Store, j: Journal) -> None:
        raise WriteFailed("database or disk is full")
    monkeypatch.setattr(Store, "journal_put", refuse)
    assert st.api.uplink_put(uplink_conf()).state == "refused"
    monkeypatch.undo()
    assert st.api.uplink_pending() is False


def test_the_tick_without_a_journal_reads_the_database_once(tmp_path, monkeypatch):
    reads: list[int] = []
    real = Store.journal

    def journal(self: Store) -> Journal | None:
        reads.append(1)
        return real(self)
    monkeypatch.setattr(Store, "journal", journal)
    st, _ = host_stand(tmp_path)
    for _ in range(3):
        assert st.api.uplink_recover() is None
        assert st.api.uplink_pending() is False
    assert len(reads) <= 1, f"такт без журнала читал базу {len(reads)} раз"


def test_the_journal_left_before_a_restart_is_known_without_reading_the_database(tmp_path, monkeypatch):
    """База читается при сборке, до потоков: первое чтение посреди работы могло бы затереть журнал, записанный
    транзакцией другого потока."""
    st, scene = _deferred(tmp_path)
    st = restart(st, scene)
    reads: list[int] = []
    real = Store.journal

    def journal(self: Store) -> Journal | None:
        reads.append(1)
        return real(self)
    monkeypatch.setattr(Store, "journal", journal)
    assert st.api.uplink_pending() is True
    assert reads == [], "журнал прочитан из базы после сборки"
