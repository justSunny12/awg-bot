"""Строка пары (`reserve/pair/store`): сопряжение, правка по слову второй стороны, удаление, удобные чтения.

Цена ошибки: строка пары, записанная мимо транзакции перехода, переживает откат сопряжения — сервер считает себя в
паре с тем, кто сопряжения не довёл (и наоборот: удаление, откатанное вместе с переходом, оставило бы автомат «без
пары», а строку — на месте); позднее слово `st` после удаления, заведшее строку заново, воскрешает удалённую пару;
перепутанные адреса /30 по роли — канал пары слушает не тот конец линка; чтение экрана, которое пишет, — лишняя
фиксация и замок записи на каждом показе.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.reserve.pair.store.model import Addrs, Peer, PeerPut
from tests5.reserve.pair_store import _make as M
from tests5.reserve.pair_store._make import FIRST_HOST, PEER, SECOND_HOST


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    return M.make(tmp_path)


def _new(rig: M.Rig, **over) -> Peer:
    return rig.committed(lambda cur: rig.store.peer_new(cur, **{**PEER, **over}))


# ── пары нет ─────────────────────────────────────────────────────────────────

def test_without_a_pair_every_read_says_none_or_empty(rig):
    s = rig.store
    assert s.peer() is None, "строки нет, а чтение отдало строку"
    assert s.paired() is False
    assert s.peer_name() == "", "имя второго сервера без пары — не пусто"
    assert (s.link(), s.addrs(), s.peer4(), s.self4()) == (None, None, None, None)


def test_without_the_tables_the_reads_say_no_pair_instead_of_failing(tmp_path):
    """Таблиц пары нет (база без схемы резерва): «пары нет» по сверке `sqlite_master`, а не отказ базы — сторож
    обновления и снимок фактов читают строку пары и на такой базе."""
    s = M.store(M.bare_kernel(tmp_path))
    assert s.peer() is None
    assert s.paired() is False


# ── сопряжение ───────────────────────────────────────────────────────────────

def test_peer_new_writes_the_row_that_the_reads_give_back(rig):
    row = _new(rig)
    assert (row.name, row.host, row.link, row.cidr, row.pair_port, row.peer_port, row.role, row.bot) == (
        PEER["name"], PEER["host"], PEER["link"], PEER["cidr"], PEER["pair_port"], PEER["peer_port"], PEER["role"],
        PEER["bot"]), f"ответ сопряжения не те поля: {row}"
    assert row.created, "момент создания не записан"
    assert rig.store.peer() == row, "чтение отдаёт не то, что записано"
    assert rig.store.paired() is True
    assert rig.store.peer_name() == "Beta" and rig.store.link() == "awgp0"


def test_peer_new_lands_only_with_the_callers_commit(rig):
    """Сопряжение откатилось (переход автомата не зафиксирован) — строки пары нет."""
    seen_inside: list[object] = []

    def pair(cur: sqlite3.Cursor) -> None:
        rig.store.peer_new(cur, **PEER)
        seen_inside.append(rig.store.peer(cur))
    rig.rolled_back(pair)
    assert isinstance(seen_inside[0], Peer), "внутри транзакции вызывающего строка не видна по его курсору"
    assert rig.store.peer() is None, "откат сопряжения оставил строку пары"
    assert rig.store.paired() is False


def test_a_new_pairing_replaces_the_previous_row(rig):
    _new(rig)
    second = _new(rig, name="Gamma", host="gamma.example.org", role="inviter", bot="DUMMY_gamma_bot")
    assert rig.store.peer() == second, "прежняя строка пары осталась после нового сопряжения"
    assert rig.store.peer_name() == "Gamma"


def test_a_rolled_back_new_pairing_keeps_the_previous_row(rig):
    first = _new(rig)
    rig.rolled_back(lambda cur: rig.store.peer_new(cur, **{**PEER, "name": "Gamma"}))
    assert rig.store.peer() == first, "откат нового сопряжения тронул прежнюю строку"


# ── адреса в /30 по роли ─────────────────────────────────────────────────────

@pytest.mark.parametrize("role, self4, peer4", [("acceptor", FIRST_HOST, SECOND_HOST),
                                                ("inviter", SECOND_HOST, FIRST_HOST)])
def test_addresses_in_the_link_follow_the_role(rig, role, self4, peer4):
    """Принявший — первый хост /30, пригласивший — второй (`wire.pair.words.pair_hosts`)."""
    _new(rig, role=role)
    assert rig.store.addrs() == Addrs(self4=self4, peer4=peer4), f"{role}: адреса перепутаны"
    assert (rig.store.self4(), rig.store.peer4()) == (self4, peer4)


# ── правка по слову второй стороны ───────────────────────────────────────────

def test_peer_put_changes_only_the_named_fields(rig):
    before = _new(rig)
    changed = rig.committed(lambda cur: rig.store.peer_put(cur, PeerPut(host="beta2.example.org", peer_port=47199)))
    after = rig.store.peer()
    assert changed is True, "правка с новыми значениями ответила «без изменений»"
    assert after is not None
    assert (after.host, after.peer_port) == ("beta2.example.org", 47199)
    assert (after.name, after.bot, after.link, after.cidr, after.pair_port, after.role, after.created) == (
        before.name, before.bot, before.link, before.cidr, before.pair_port, before.role, before.created), \
        "правка тронула неназванные поля"


def test_peer_put_with_the_same_values_says_false(rig):
    _new(rig)
    assert rig.committed(lambda cur: rig.store.peer_put(cur, PeerPut(name="Beta", bot=PEER["bot"]))) is False
    assert rig.committed(lambda cur: rig.store.peer_put(cur, PeerPut())) is False, "пустая правка — не изменение"


def test_a_late_st_after_unpairing_does_not_bring_the_row_back(rig):
    """Пары нет — правка ничего не заводит, ответ `False`."""
    assert rig.committed(lambda cur: rig.store.peer_put(cur, PeerPut(name="Beta", host="beta.example.org"))) is False
    assert rig.store.peer() is None, "позднее слово второй стороны завело строку пары"


def test_a_rolled_back_peer_put_leaves_the_old_values(rig):
    before = _new(rig)
    rig.rolled_back(lambda cur: rig.store.peer_put(cur, PeerPut(name="Renamed")))
    assert rig.store.peer() == before, "откат правки оставил новое имя"


# ── удаление ─────────────────────────────────────────────────────────────────

def test_peer_drop_removes_the_row_once(rig):
    _new(rig)
    assert rig.committed(rig.store.peer_drop) is True
    assert rig.store.peer() is None and rig.store.paired() is False
    assert rig.committed(rig.store.peer_drop) is False, "второе удаление ответило «было что удалять»"


def test_a_rolled_back_unpairing_keeps_the_row(rig):
    before = _new(rig)
    rig.rolled_back(rig.store.peer_drop)
    assert rig.store.peer() == before, "откат перехода удаления снял строку пары"


def test_peer_drop_leaves_the_monthly_traffic_totals(rig):
    """Итоги трафика через второй сервер — данные администратора: удаление пары их не трогает (как в 4.2.0)."""
    _new(rig)
    rig.store.month_put(None, "2026-01", "out", 1000, 2000)
    rig.committed(rig.store.peer_drop)
    row = rig.store.month("2026-01", "out")
    assert row is not None and (row.rx, row.tx) == (1000, 2000), "удаление пары стёрло итоги трафика"


# ── чтения ничего не пишут ───────────────────────────────────────────────────

def test_reads_without_a_cursor_commit_nothing(rig, tmp_path):
    _new(rig)
    rig.store.month_put(None, "2026-01", "in", 1, 2)
    watcher = sqlite3.connect(tmp_path / "pair.db")
    try:
        before = watcher.execute("PRAGMA data_version").fetchone()[0]
        s = rig.store
        s.peer(), s.paired(), s.peer_name(), s.link(), s.addrs(), s.peer4(), s.self4()
        s.months(), s.month("2026-01", "in")
        after = watcher.execute("PRAGMA data_version").fetchone()[0]
    finally:
        watcher.close()
    assert after == before, "чтение строки пары или итогов зафиксировало запись в базе"
