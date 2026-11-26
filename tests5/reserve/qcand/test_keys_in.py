"""Сторона ключей резерва: приём слова `qkeys`, запись `rsv_qkeys_in`, ответ `qkeys_ok`, чтения по поколению пакета."""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.quorum.cand_model import PeerKeys, PeerKeysState, PeerQ
from awgbot.agent.reserve.quorum.qk_side import OWNER
from awgbot.agent.wire.quorum.words import QKeysOk
from tests5.reserve.pair_keys._make import Rollback
from tests5.reserve.qcand._facts import (ACCEPTER, CBOX, CY, INVITER, KEY, LOGGER, MF, QBOX, SECRETS, Y, keys,
                                         keys_rig, pkg, qf, word)
from tests5.reserve.qcand._make import NOW
from tests5.reserve.qkeys._make import codes

TAKEN, REFUSED, BAD = "qkeys_in_taken", "qkeys_in_refused", "qkeys_in_bad"
MF2 = "dummymf2"


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def _fields(caplog: pytest.LogCaptureFixture, code: str) -> list[str]:
    return [str(r.args[1]) for r in caplog.records if isinstance(r.args, tuple) and r.args and r.args[0] == code]


def test_first_word_stored_and_acked(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = keys_rig(tmp_path)
    at_say: list[tuple[PeerKeysState | None, bool]] = []

    def on_say(word: Any) -> bool:
        at_say.append((rig.rec(), rig.kernel.conn().in_transaction))
        return True

    rig.session.reset("say").answer_with("say", on_say)
    assert rig.side.qkeys_in(word(poly=3, m_gen=4, c_gen=5)) is True
    rec = rig.rec()
    assert rec == PeerKeysState(cur=PeerKeys(l="a", m_gen=4, mf=MF, c_gen=5, cy=CY, cbox=CBOX, at=rig.now(), q_gen=3,
                                             thr=2, qf=qf(3), y=Y, qbox=QBOX), prev=None)
    assert rig.acks() == [QKeysOk(l="a", m_gen=4, c_gen=5, mf=MF, q_gen=3, qf=qf(3))]
    assert at_say == [(rec, False)]                      # ответ — после фиксации записи
    assert codes(caplog) == [TAKEN]


def test_ack_without_poly_has_no_q_fields(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    assert rig.side.qkeys_in(word()) is True
    assert rig.acks() == [QKeysOk(l="a", m_gen=1, c_gen=1, mf=MF, q_gen=None, qf=None)]
    cur = (rig.rec() or pytest.fail("записи нет")).cur
    assert (cur.q_gen, cur.thr, cur.qf, cur.y, cur.qbox) == (0, 0, "", "", "")


@pytest.mark.parametrize("role,paired,line", [(ACCEPTER, True, "b"), (INVITER, True, "a"), (ACCEPTER, False, "a"),
                                              (INVITER, False, "b")])
def test_not_my_line(tmp_path: Path, caplog: pytest.LogCaptureFixture, role: str, paired: bool, line: str) -> None:
    rig = keys_rig(tmp_path, role=role, paired=paired)
    assert rig.side.qkeys_in(word(poly=1, l=line)) is False
    assert rig.raw() is None and rig.acks() == [] and codes(caplog) == []


def test_inviter_takes_line_b(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path, role=INVITER)
    assert rig.side.qkeys_in(word(l="b")) is True
    assert (rig.rec() or pytest.fail("записи нет")).cur.l == "b"


POLY = ("q_gen", "thr", "y", "qbox", "qf")
REFUSALS: list[tuple[str, dict[str, Any], str]] = [
    ("x", {"x": 2}, "x"),
    ("cy-short", {"cy": CY[:-2]}, "cy"),
    ("cy-long", {"cy": CY + "ab"}, "cy"),
    ("cy-not-hex", {"cy": "zz" * 16}, "cy"),
    ("cy-spaced", {"cy": CY[:-2] + "  "}, "cy"),
    ("cbox-short", {"cbox": CBOX[:-2]}, "cbox"),
    ("cbox-long", {"cbox": CBOX + "ab"}, "cbox"),
    ("cbox-not-hex", {"cbox": "zz" + CBOX[2:]}, "cbox"),
    *((f"no-{f}", {f: None}, "poly") for f in POLY),
    ("y-short", {"y": Y[:-2]}, "y"),
    ("y-not-hex", {"y": "zz" + Y[2:]}, "y"),
    ("qbox-long", {"qbox": QBOX + "ab"}, "qbox"),
    ("qf-empty", {"qf": ""}, "qf"),
    ("q-gen-zero", {"q_gen": 0}, "q_gen"),
    ("thr-zero", {"thr": 0}, "thr"),
    ("thr-one", {"thr": 1}, "thr"),
]


@pytest.mark.parametrize("change,field", [(c, f) for _, c, f in REFUSALS], ids=[n for n, _, _ in REFUSALS])
def test_refused(tmp_path: Path, caplog: pytest.LogCaptureFixture, change: dict[str, Any], field: str) -> None:
    rig = keys_rig(tmp_path)
    assert rig.side.qkeys_in(word(poly=3, **change)) is True
    assert rig.raw() is None and rig.acks() == []
    assert codes(caplog) == [REFUSED] and _fields(caplog, REFUSED) == [f"{field}"]


def test_refused_keeps_older_record(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word())
    before = rig.raw()
    assert rig.side.qkeys_in(word(m_gen=2, mf=MF2, cy="")) is True
    assert rig.raw() == before and len(rig.acks()) == 1


def test_threshold_one_refused_record_intact(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word(poly=3))
    before = rig.raw()
    assert rig.side.qkeys_in(word(poly=4, thr=1)) is True
    assert rig.raw() == before and len(rig.acks()) == 1
    assert rig.side.qkeys_in(word(poly=4, thr=2)) is True and len(rig.acks()) == 2


def test_record_with_threshold_one_read_as_none(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.put(keys(NOW, poly=3, thr=1))
    assert rig.side.chosen(None) is None and rig.side.info(pkg()) is None and rig.side.code_box(pkg()) is False
    rig.put(keys(NOW, poly=3, thr=2))
    assert rig.restart().chosen(None) == keys(NOW, poly=3)


def test_same_word_again_not_rewritten(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word(poly=3))
    first, writes = rig.now(), rig.state.writes
    rig.clock.shift(seconds=90)
    assert rig.side.qkeys_in(word(poly=3)) is True
    assert rig.state.writes == writes
    assert (rig.rec() or pytest.fail("записи нет")).cur.at == first != rig.now()
    assert rig.acks() == [QKeysOk(l="a", m_gen=1, c_gen=1, mf=MF, q_gen=3, qf=qf(3))] * 2


def test_new_m_shifts_prev(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word(poly=3))
    first = rig.now()
    rig.clock.shift(seconds=60)
    rig.side.qkeys_in(word(m_gen=2, mf=MF2))
    assert rig.rec() == PeerKeysState(cur=keys(rig.now(), m_gen=2, mf=MF2), prev=keys(first, poly=3))
    assert rig.acks()[-1] == QKeysOk(l="a", m_gen=2, c_gen=1, mf=MF2)


def test_same_gen_other_print_shifts_prev(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word())
    rig.side.qkeys_in(word(mf=MF2))
    assert rig.rec() == PeerKeysState(cur=keys(rig.now(), mf=MF2), prev=keys(rig.now()))


def test_third_m_drops_oldest(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    for m_gen in (1, 2, 3):
        rig.side.qkeys_in(word(m_gen=m_gen, mf=f"dummymf{m_gen}"))
    rec = rig.rec() or pytest.fail("записи нет")
    assert (rec.cur.m_gen, rec.prev.m_gen if rec.prev else None) == (3, 2)


def test_same_m_replaces_in_place_keeps_prev(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word())
    old = keys(rig.now())
    rig.side.qkeys_in(word(m_gen=2, mf=MF2, poly=3))
    rig.clock.shift(seconds=30)
    rig.side.qkeys_in(word(m_gen=2, mf=MF2, poly=4))     # новый многочлен того же `M`
    assert rig.rec() == PeerKeysState(cur=keys(rig.now(), m_gen=2, mf=MF2, poly=4), prev=old)
    rig.side.qkeys_in(word(m_gen=2, mf=MF2, c_gen=7))    # её кворум больше не решает: слово без многочлена
    assert rig.rec() == PeerKeysState(cur=keys(rig.now(), m_gen=2, mf=MF2, c_gen=7), prev=old)
    assert rig.acks()[-1] == QKeysOk(l="a", m_gen=2, c_gen=7, mf=MF2)


def test_record_of_other_line_is_replaced(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.put(keys(NOW, l="b"), keys(NOW, l="b", m_gen=0))
    assert rig.side.qkeys_in(word()) is True
    assert rig.rec() == PeerKeysState(cur=keys(rig.now()), prev=None)


@pytest.mark.parametrize("outcome", [False, RuntimeError("DUMMY")])
def test_say_failed_record_stays(tmp_path: Path, outcome: bool | BaseException) -> None:
    rig = keys_rig(tmp_path)
    rig.session.reset("say")
    if isinstance(outcome, BaseException):
        rig.session.raises("say", outcome)
    else:
        rig.session.answer("say", outcome)
    assert rig.side.qkeys_in(word(poly=3)) is True
    assert rig.rec() == PeerKeysState(cur=keys(rig.now(), poly=3), prev=None)
    assert len(rig.acks()) == 1


def test_tx_failure_propagates_no_ack(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.state.fail_put = True
    with pytest.raises(sqlite3.OperationalError):
        rig.side.qkeys_in(word(poly=3))
    assert rig.acks() == [] and rig.raw() is None
    assert not rig.kernel.conn().in_transaction
    rig.state.fail_put = False
    assert rig.side.qkeys_in(word(poly=3)) is True and rig.rec() is not None


def test_bad_record_read_as_none_then_replaced(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = keys_rig(tmp_path)
    rig.state.inner.put(KEY, "{")
    assert rig.side.chosen(None) is None and rig.side.info(pkg()) is None and rig.side.code_box(pkg()) is False
    assert codes(caplog) == [BAD]                        # одна строка на процесс, сколько бы ни читали
    assert rig.side.qkeys_in(word()) is True
    assert rig.rec() == PeerKeysState(cur=keys(rig.now()), prev=None)
    assert codes(caplog) == [BAD, TAKEN]
    rig.restart()
    rig.state.inner.put(KEY, "[]")
    assert rig.side.chosen(None) is None
    assert codes(caplog) == [BAD, TAKEN, BAD]            # новый процесс — строка снова


M1, M2 = keys(NOW, poly=3), keys(NOW, m_gen=2, mf=MF2)
CHOSEN: list[tuple[str, PeerKeys | None, PeerKeys | None, PkgIn | None, PeerKeys | None]] = [
    ("no-record", None, None, pkg(), None),
    ("no-pkg", M2, M1, None, M2),
    ("pkg-of-cur", M2, M1, pkg(2, MF2), M2),
    ("pkg-of-prev", M2, M1, pkg(1, MF), M1),
    ("pkg-third", M2, M1, pkg(3, "dummymf3"), M2),
    ("no-prev-pkg-other", M2, None, pkg(1, MF), M2),
    ("pkg-prev-number-other-print", M2, M1, pkg(1, MF2), M2),
]


@pytest.mark.parametrize("cur,prev,box,want", [c[1:] for c in CHOSEN], ids=[c[0] for c in CHOSEN])
def test_chosen(tmp_path: Path, cur: PeerKeys | None, prev: PeerKeys | None, box: PkgIn | None,
                want: PeerKeys | None) -> None:
    rig = keys_rig(tmp_path)
    if cur is not None:
        rig.put(cur, prev)
    assert rig.side.chosen(box) == want
    assert rig.state.writes == 0


def test_info(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    assert rig.side.info(None) is None
    rig.put(M2, M1)
    assert rig.side.info(pkg(2, MF2)) == PeerQ(q_gen=0, qf="", thr=0, own=False, box=False)
    assert rig.side.info(None) == PeerQ(q_gen=0, qf="", thr=0, own=False, box=False)
    assert rig.side.info(pkg(1, MF)) == PeerQ(q_gen=3, qf=qf(3), thr=2, own=True, box=True)
    rig.put(replace(M1, thr=5), None)
    assert rig.side.info(None) == PeerQ(q_gen=3, qf=qf(3), thr=5, own=True, box=True)


BOXES: list[tuple[str, bool, PkgIn | None, bool]] = [
    ("no-record", False, pkg(2, MF2), False),
    ("no-pkg", True, None, False),
    ("pkg-of-cur", True, pkg(2, MF2), True),
    ("pkg-other-m", True, pkg(3, "dummymf3"), False),
    ("pkg-of-prev", True, pkg(1, MF), True),
    ("same-number-other-print", True, pkg(2, MF), False),
]


@pytest.mark.parametrize("stored,box,want", [c[1:] for c in BOXES], ids=[c[0] for c in BOXES])
def test_code_box(tmp_path: Path, stored: bool, box: PkgIn | None, want: bool) -> None:
    rig = keys_rig(tmp_path)
    if stored:
        rig.put(M2, M1)
    assert rig.side.code_box(box) is want


def test_unpaired_drops_in_callers_tx(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.unpaired()                                  # записи нет — ничего
    rig.side.qkeys_in(word(poly=3))
    with pytest.raises(Rollback):
        with rig.kernel.tx(immediate=True, owner=OWNER):
            rig.side.unpaired()
            assert rig.raw() is None
            raise Rollback()
    assert rig.rec() is not None                         # откат вызывающего вернул запись: своей фиксации нет
    with rig.kernel.tx(immediate=True, owner=OWNER):
        rig.side.unpaired()
    assert rig.raw() is None
    rig.state.inner.put(KEY, "{")                        # запись не по форме снимается так же
    with rig.kernel.tx(immediate=True, owner=OWNER):
        rig.side.unpaired()
    assert rig.raw() is None


def test_log_has_no_secrets(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word(poly=3))
    rig.side.qkeys_in(word(m_gen=2, mf=MF2, poly=4))
    rig.side.qkeys_in(word(poly=3, y=Y + "ab"))
    rig.side.qkeys_in(word(poly=3, cbox=CBOX[:-2]))
    rig.session.reset("say").raises("say", RuntimeError(CY))
    rig.side.qkeys_in(word(m_gen=3, mf="dummymf3", poly=5))
    assert codes(caplog)[:4] == [TAKEN, TAKEN, REFUSED, REFUSED] and len(codes(caplog)) == 6
    assert not [s for s in SECRETS if s in caplog.text]
    assert not [s for s in (Y[:16], CBOX[:16], QBOX[:16]) if s in caplog.text]
