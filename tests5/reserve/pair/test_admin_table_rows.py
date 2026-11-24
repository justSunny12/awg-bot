"""Тест-строки таблицы автомата `peer_admin`: строки целевой таблицы, вошедшие в таблицу, — состояние после,
запомненное в строке и события каталога; строки одного события различаются охранами. Таблица берётся из модуля,
подпакет не собирается."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.reserve.fsm.table import Event, Row
from awgbot.agent.reserve.pair import admin_table as A
from awgbot.agent.reserve.pair.model import PEER_ADMIN_STATES, AdminSeen, PeerAdminData, PeerAdminFacts

from ._rows import emitted, fire, in_catalog, row, table_shape, which

# строки целевой таблицы, вошедшие правилом под своим номером
ENTERED = {"peer_admin.T01", "peer_admin.T02", "peer_admin.T04", "peer_admin.T05", "peer_admin.T06",
           "peer_admin.T11"}
# строки целевой таблицы, правилом не ставшие: прежняя форма `st`, «без смены», срыв транзакции, «открыл бот»,
# отказ удаления пары
LEFT_OUT = {"peer_admin.T03", "peer_admin.T07", "peer_admin.T08", "peer_admin.T09", "peer_admin.T10",
            "peer_admin.T10b", "peer_admin.T11b"}
# то же правило вторым событием сопряжения
EXTRA = {"peer_admin.T01c", "peer_admin.T02c"}
TARGET_ROWS = 13

CHANGED, CLASH = ("evt_reservePair_admin_changed", ""), ("evt_reservePair_admin_clash", "")


def ref(subject: str, handle: str = "") -> BindingRef:
    return BindingRef(provider="telegram", subject=subject, label="", handle=handle)  # type: ignore[arg-type]


ALICE, ALICE2, BOB = (ref("1001", "alice"),), (ref("1001", "alice"), ref("1002")), (ref("2001", "bob"),)


def fx(**kw: object) -> A.Facts:
    base = PeerAdminFacts(paired=True, jrn="holder")
    return A.Facts(base=replace(base, **kw), peer="beta")  # type: ignore[arg-type]


def seen(print_: str, refs: tuple[BindingRef, ...], put: str = "applied", same: bool = False) -> AdminSeen:
    return AdminSeen(print=print_, refs=refs, put=put, same=same)  # type: ignore[arg-type]


def named(print_: str = "p1", refs: tuple[BindingRef, ...] = ALICE, clash: str = "") -> Row:
    return row("peer_admin", "named", PeerAdminData(print=print_, refs=refs, clash=clash))


NONE = row("peer_admin", "none", PeerAdminData())

# (строка, исходная строка автомата, событие, факты, состояние после, данные после, события каталога)
CASES = [
    ("peer_admin.T01", NONE, Event("word:pair_admin", seen("p1", ALICE, same=True)), fx(), "named",
     PeerAdminData(print="p1", refs=ALICE, same=True), []),
    ("peer_admin.T01c", NONE, Event("word:accept_commit", seen("p1", ALICE)), fx(), "named",
     PeerAdminData(print="p1", refs=ALICE), []),
    ("peer_admin.T01", named("p0", BOB, clash="p9"), Event("word:pair_admin", seen("p1", ALICE)), fx(), "named",
     PeerAdminData(print="p1", refs=ALICE), []),
    ("peer_admin.T02", NONE, Event("word:pair_admin", seen("", (), "empty")), fx(), "none", PeerAdminData(), []),
    ("peer_admin.T02", NONE, Event("word:pair_admin", seen("p1", ALICE, "elsewhere")), fx(), "none",
     PeerAdminData(), []),
    ("peer_admin.T02c", NONE, Event("word:accept_commit", seen("p1", ALICE, "over")), fx(), "none",
     PeerAdminData(), []),
    ("peer_admin.T02c", named("p0", BOB), Event("word:accept_commit", seen("", (), "empty")), fx(), "none",
     PeerAdminData(), []),
    ("peer_admin.T04", named(), Event("word:st", seen("p2", BOB)), fx(), "named",
     PeerAdminData(print="p2", refs=BOB), [CHANGED]),
    ("peer_admin.T04", named(), Event("word:st", seen("p2", ALICE2)), fx(), "named",
     PeerAdminData(print="p2", refs=ALICE2), []),
    ("peer_admin.T04", NONE, Event("word:st", seen("p1", ALICE)), fx(), "named",
     PeerAdminData(print="p1", refs=ALICE), []),
    ("peer_admin.T04", named(), Event("word:st", seen("p2", BOB)), fx(jrn="fenced"), "named",
     PeerAdminData(print="p2", refs=BOB), [CHANGED]),
    ("peer_admin.T05", named(), Event("word:st", seen("p2", BOB, "elsewhere")), fx(), "named",
     PeerAdminData(print="p1", refs=ALICE, clash="p2"), [CLASH]),
    ("peer_admin.T05", named(), Event("word:st", seen("p2", BOB, "over")), fx(), "named",
     PeerAdminData(print="p1", refs=ALICE, clash="p2"), []),
    ("peer_admin.T05", named(clash="p2"), Event("word:st", seen("p3", BOB, "elsewhere")), fx(), "named",
     PeerAdminData(print="p1", refs=ALICE, clash="p3"), [CLASH]),
    ("peer_admin.T06", named(clash="p2"), Event("word:st", seen("p2", BOB)), fx(), "named",
     PeerAdminData(print="p2", refs=BOB), [CHANGED]),
    ("peer_admin.T06", named(clash="p2"), Event("word:st", seen("p3", ALICE2)), fx(), "named",
     PeerAdminData(print="p3", refs=ALICE2), []),
    ("peer_admin.T11", named(clash="p2"), Event("unpair"), fx(paired=False), "none", PeerAdminData(), []),
    ("peer_admin.T11", NONE, Event("unpair"), fx(paired=False), "none", PeerAdminData(), []),
]
IDS = [f"{i:02d}-{c[0]}" for i, c in enumerate(CASES)]


@pytest.mark.parametrize("rid, r, ev, f, dst, data, emits", CASES, ids=IDS)
def test_row(rid: str, r: Row, ev: Event, f: A.Facts, dst: str, data: PeerAdminData,
             emits: list[tuple[str, str]]) -> None:
    assert which(A.TABLE, r, ev, f) == rid
    nxt = fire(A.TABLE, r, ev, f)
    assert (nxt.row.state, nxt.row.data) == (dst, data)
    assert emitted(nxt) == emits
    assert not nxt.effects and not nxt.sends
    for e in nxt.emits:
        in_catalog(e)
        assert e.fields == {"peer": "beta"}


# строки события `word:st` делят состояния: какая из них срабатывает и когда — ни одна
GUARDS = [
    ("тот же отпечаток", named(), Event("word:st", seen("p1", ALICE)), fx(), ""),
    ("тот же отпечаток, не применился", named(), Event("word:st", seen("p1", ALICE, "elsewhere")), fx(), ""),
    ("следование ждёт возврата эпохи", named(), Event("word:st", seen("p2", BOB)), fx(jrn="following"), ""),
    ("следование: и отметка не ставится", named(), Event("word:st", seen("p2", BOB, "elsewhere")),
     fx(jrn="following"), ""),
    ("пары нет", named(), Event("word:st", seen("p2", BOB)), fx(paired=False), ""),
    ("отметка на то же значение — раз", named(clash="p2"), Event("word:st", seen("p2", BOB, "elsewhere")), fx(), ""),
    ("отметка сверх предела на то же значение — раз", named(clash="p2"), Event("word:st", seen("p2", BOB, "over")),
     fx(), ""),
    ("применился без отметки", named(), Event("word:st", seen("p2", BOB)), fx(), "peer_admin.T04"),
    ("применился при отметке", named(clash="p9"), Event("word:st", seen("p2", BOB)), fx(), "peer_admin.T06"),
    ("не применился", named(), Event("word:st", seen("p2", BOB, "over")), fx(), "peer_admin.T05"),
    ("сопряжение: применился", NONE, Event("word:accept_commit", seen("p1", ALICE)), fx(), "peer_admin.T01c"),
    ("сопряжение: не применился", NONE, Event("word:pair_admin", seen("p1", ALICE, "over")), fx(), "peer_admin.T02"),
    ("сопряжение без тела", NONE, Event("word:pair_admin"), fx(), ""),
]


@pytest.mark.parametrize("name, r, ev, f, rid", GUARDS, ids=[g[0] for g in GUARDS])
def test_guard(name: str, r: Row, ev: Event, f: A.Facts, rid: str) -> None:
    assert which(A.TABLE, r, ev, f) == rid


def test_view() -> None:
    v = A.view(row("peer_admin", "named", PeerAdminData(print="p1", refs=ALICE, same=True, clash="p2")))
    assert (v.named, v.same, v.clash) == (True, True, True)
    none = A.view(NONE)
    assert (none.named, none.same, none.clash) == (False, False, False)


def test_table_lists_exactly_the_named_rows() -> None:
    table_shape(A.TABLE, PEER_ADMIN_STATES, A.EVENTS)
    assert {t.id for t in A.TABLE} == ENTERED | EXTRA
    assert not ENTERED & LEFT_OUT and not EXTRA & (ENTERED | LEFT_OUT)
    assert len(ENTERED) + len(LEFT_OUT) == TARGET_ROWS


def test_every_rule_has_a_row_test() -> None:
    assert {c[0] for c in CASES} == {t.id for t in A.TABLE}
