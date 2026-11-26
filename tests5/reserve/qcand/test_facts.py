"""Читатель фактов `quorum_cand`: каждое поле снимка, кого он зовёт и кого не зовёт."""
from __future__ import annotations

from collections import Counter
from dataclasses import fields, replace
from pathlib import Path
from typing import Any, get_args

import pytest

from awgbot.agent.quorum import model as qm
from awgbot.agent.quorum.model import Members, Off, Timing
from awgbot.agent.reserve.fsm.views import InState, PeerAdminView
from awgbot.agent.reserve.model import ASK_S
from awgbot.agent.reserve.quorum.cand_blind import OwnLook
from awgbot.agent.reserve.quorum.cand_model import CandData, CandFacts, PeerQ
from awgbot.agent.wire.pair.st import OutWord
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import QMem
from awgbot.proto.types import Net4
from tests5.reserve.qcand._facts import ACCEPTER, INVITER, MF, keys_rig, pkg, qf, word
from tests5.reserve.qcand._make import FORM, PQ, WP, at, inn
from tests5.reserve.qcand._reader import STORE_NAME, make

DIGITS = tuple(f.name for f in fields(TimingDigits))
FREE = ("idle", "relaying")                              # приём её пользователей не идёт


def test_unpaired_calls_no_services(tmp_path: Path) -> None:
    rig = make(tmp_path, paired=False, data=CandData(peer=FORM))
    rig.inn = inn("serving")
    rig.said(rig.quo(why=("keys",)), out="leaving")
    rig.ses = replace(rig.ses, up=True, down_since=at(5), line_peer="5.1.0")
    rig.adm = PeerAdminView(named=True, same=True, clash=False)
    rig.sees, rig.live, rig.box, rig.pq, rig.code_box, rig.admin_open = True, ("a1",), pkg(), PQ, True, True
    rig.blocks = {"dead": "damper", "code": "code_closed"}
    assert rig.facts() == CandFacts(
        paired=False, side=None, members=None, active=False, off=(), timing=None, me_in=False, v=0, inn=rig.inn,
        block=None, code_block=None, own="new", blind=False, peer_alive=False, down_since=None, code_box=False,
        exists=True, me="Alpha")
    # память о слепоте снимается вызовом «пары нет»; о второй стороне не спрошен никто
    assert Counter(rig.calls) == Counter([("look", None, False, rig.own().up_s), ("exists",), ("name",)])
    assert rig.services() == {"alive": 0, "block": 0, "peer_name": 0}
    rig.exists = False
    assert rig.facts().exists is False


@pytest.mark.parametrize("role,side,mine", [(INVITER, "b", "a"), (ACCEPTER, "a", "b")])
def test_side_is_other_letter(tmp_path: Path, role: str, side: str, mine: str) -> None:
    rig = make(tmp_path, role=role)
    f, c = rig.facts(), rig.core()
    assert (f.paired, f.side) == (True, side) and (c.paired, c.side, c.mine) == (True, side, mine)
    assert ("look", side, False, rig.own().up_s) in rig.calls


@pytest.mark.parametrize("members,me_in,v", [
    (FORM.members, True, 3),
    (("a", "a1", "a2"), False, 2),                       # своей буквы в составе нет
    (("b", "a1"), True, 0),                              # её буквы нет: счёта нет, снимок цел
    (None, False, 0),
])
def test_members_me_in_v(tmp_path: Path, members: tuple[str, ...] | None, me_in: bool, v: int) -> None:
    form = MembersForm("a", 3, members) if members is not None else None
    f = make(tmp_path, data=CandData(peer=form)).facts()
    assert f.members == (Members(form) if form is not None else None)
    assert (f.me_in, f.v) == (me_in, v)


def test_quo_fields(tmp_path: Path) -> None:
    rig = make(tmp_path)
    hers = replace(rig.own().digits(), up_seconds=99, tie_seconds=333)
    rig.said(rig.quo(active=True, g=5, port=40000, tm=hers))
    f = rig.facts()
    assert (f.active, f.st_g) == (True, 5)
    assert f.timing == Timing.of(hers, 40000) and f.timing.up_s == 99 and f.timing.port == 40000
    rig.said(rig.quo(active=False, g=6))
    f = rig.facts()
    assert (f.active, f.st_g, f.timing) == (False, 6, rig.own())


@pytest.mark.parametrize("said", [False, True])
def test_no_st_yet(tmp_path: Path, said: bool) -> None:
    rig = make(tmp_path)
    if said:
        rig.said(None, name="")                          # `st` есть, а о кворуме и об имени она не сказала
    f = rig.facts()
    assert (f.active, f.timing, f.off, f.st_g, f.peer_leaving) == (False, None, (), 0, False)
    assert f.peer == STORE_NAME


OFFS: list[tuple[str, dict[str, int], int, str, tuple[str, ...], tuple[Off, ...]]] = [
    ("hers-only", {}, 0, "", ("no_gateways", "keys"), (Off("no_gateways"), Off("keys"))),
    ("none", {}, 0, "", (), ()),
    *((f"digit-{d}", {d: 1}, 0, "", ("keys",), (Off("timing"), Off("keys"))) for d in DIGITS),
    ("port-only", {}, 1, "", (), ()),
    ("line", {}, 0, "5.1.0", (), (Off("release"),)),
    ("release-both", {}, 0, "5.1.0", ("release",), (Off("release"),)),
    ("release-hers", {}, 0, "", ("keys", "release"), (Off("keys"), Off("release"))),
    ("junk-skipped", {}, 0, "", ("bogus", "timing", "slot:x", "keys:1", "keys"), (Off("keys"),)),
    ("hers-twice", {}, 0, "", ("keys", "slot:7", "keys"), (Off("keys"), Off("slot", slot=7))),
    ("all-kinds", {"probe_seconds": 5}, 0, "5.1.0", ("overlap:192.0.2.0/24", "release", "bogus", "not_acked"),
     (Off("timing"), Off("release"), Off("overlap", net=Net4("192.0.2.0/24")), Off("not_acked"))),
]


@pytest.mark.parametrize("delta,port,line,why,want", [c[1:] for c in OFFS], ids=[c[0] for c in OFFS])
def test_off_order_and_dedup(tmp_path: Path, delta: dict[str, int], port: int, line: str, why: tuple[str, ...],
                             want: tuple[Off, ...]) -> None:
    rig = make(tmp_path)
    own = rig.own()
    hers = replace(own.digits(), **{k: getattr(own.digits(), k) + n for k, n in delta.items()})
    rig.said(rig.quo(why=why, tm=hers, port=own.port + port, active=False))
    rig.ses = replace(rig.ses, line_peer=line)
    assert rig.facts().off == want


def test_line_differs_without_st(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.ses = replace(rig.ses, line_peer="5.1.0")
    assert rig.facts().off == (Off("release"),)


def test_blocks(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert (rig.facts().block, rig.facts().code_block) == (None, None)
    rig.blocks = {"dead": "damper", "code": "code_closed"}
    before = len(rig.block_kinds())
    f = rig.facts()
    assert (f.block, f.code_block) == ("damper", "code_closed")
    assert rig.block_kinds()[before:] == ["dead", "code"]


@pytest.mark.parametrize("state", get_args(InState))
def test_own_fields_from_eye(tmp_path: Path, state: str) -> None:
    rig = make(tmp_path, settings={qm.UP_S.key: 77})
    rig.said(rig.quo(tm=replace(rig.own().digits(), up_seconds=99)))
    rig.inn, rig.look = inn(state), OwnLook("sus", at(3), 9, True)
    f = rig.facts()
    assert (f.own, f.own_since, f.own_e, f.blind) == ("sus", at(3), 9, True)
    assert [c for c in rig.calls if c[0] == "look"] == [("look", "a", state not in FREE, 77)]   # цифры свои, не её
    rig.look = OwnLook("new", None, None, False)
    f = rig.facts()
    assert (f.own, f.own_since, f.own_e, f.blind) == ("new", None, None, False)


@pytest.mark.parametrize("alive", [True, False])
def test_session_fields(tmp_path: Path, alive: bool) -> None:
    rig = make(tmp_path)
    rig.alive = alive
    rig.ses = replace(rig.ses, up=alive, down_since=None if alive else at(40))
    f = rig.facts()
    assert (f.peer_alive, f.session_up, f.down_since) == (alive, alive, None if alive else at(40))
    rig.alive = not alive                                # живость и сессия — разные факты: открыта, а молчит
    f = rig.facts()
    assert (f.peer_alive, f.session_up) == (not alive, alive)


def test_mem_fields(tmp_path: Path) -> None:
    rig = make(tmp_path)
    f = rig.facts()
    assert (f.exists, f.gw_sees, f.gw_live) == (True, False, ())
    rig.exists, rig.sees, rig.live = False, True, ("a1", "a2")
    f = rig.facts()
    assert (f.exists, f.gw_sees, f.gw_live) == (False, True, ("a1", "a2"))


def test_names(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.said(rig.quo())
    f = rig.facts()
    assert (f.me, f.peer) == ("Alpha", "Beta-said")
    assert rig.services()["peer_name"] == 0              # она назвалась сама — строку пары об имени не спрашивают
    rig.me = ""
    rig.said(rig.quo(), name="")
    f = rig.facts()
    assert (f.me, f.peer) == ("", STORE_NAME)            # не названо — пусто: букву линии подставят правила


def test_ask_s_from_settings(tmp_path: Path) -> None:
    assert make(tmp_path / "a").facts().ask_s == ASK_S.default
    assert make(tmp_path / "b", settings={ASK_S.key: 25}).facts().ask_s == 25


@pytest.mark.parametrize("out", get_args(OutWord))
def test_peer_leaving(tmp_path: Path, out: str) -> None:
    rig = make(tmp_path)
    rig.said(rig.quo(), out=out)
    assert rig.facts().peer_leaving is (out == "leaving")


@pytest.mark.parametrize("named,same,opened", [(True, False, True), (True, True, False), (False, False, False)])
def test_admin_fields(tmp_path: Path, named: bool, same: bool, opened: bool) -> None:
    rig = make(tmp_path)
    rig.adm, rig.admin_open = PeerAdminView(named=named, same=same, clash=True), opened
    f = rig.facts()
    assert (f.peer_admin, f.same_admin, f.peer_admin_open) == (named, same, opened)
    assert rig.calls.count(("admin_open",)) == 1


def test_pkg_and_keys(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.box, rig.pq, rig.code_box = pkg(), PQ, True
    f = rig.facts()
    assert (f.pkg, f.pq, f.code_box) == (True, PQ, True)
    assert rig.calls.count(("pkg",)) == 1                # одна отметка пакета на снимок — она же обоим чтениям
    asked = [c for c in rig.calls if c[0] in ("info", "code_box")]
    assert sorted(c[0] for c in asked) == ["code_box", "info"] and all(c[1] is rig.box for c in asked)
    rig.calls.clear()
    rig.box, rig.pq, rig.code_box = None, None, False
    f = rig.facts()
    assert (f.pkg, f.pq, f.code_box) == (False, None, False)
    assert Counter(c for c in rig.calls if c[0] in ("info", "code_box")) == Counter([("info", None),
                                                                                    ("code_box", None)])


@pytest.mark.parametrize("paired", [True, False])
def test_core_calls_no_services(tmp_path: Path, paired: bool) -> None:
    rig = make(tmp_path, paired=paired, data=CandData(peer=FORM, line_e=3), settings={qm.UP_S.key: 77})
    rig.inn = inn("serving")
    rig.said(rig.quo(g=4))
    with rig.kernel.tx(immediate=True) as cur:
        c = rig.reader.core(cur)
        assert rig.store.calls_of("peer")[-1]["cur"] is cur      # строка пары — курсором вызывающего
    assert rig.calls == [] and rig.services() == {"alive": 0, "block": 0, "peer_name": 0}
    assert c.d == CandData(peer=FORM, line_e=3) and c.members == Members(FORM)
    assert (c.paired, c.side, c.mine) == ((True, "a", "b") if paired else (False, None, None))
    assert c.quo == rig.quo(g=4) and c.ses == rig.ses and c.inn == rig.inn
    assert c.own == rig.own() and c.own.up_s == 77


def test_reader_drives_table(tmp_path: Path) -> None:
    rig = make(tmp_path)
    form = MembersForm("a", 2, FORM.members)
    assert rig.send(WP, QMem("a", 2, FORM.members)) == "T01"     # пара есть, линия слова — её: по настоящему снимку
    assert rig.data().peer_next == form and rig.facts().members is None
    rig.said(rig.quo(g=1))
    assert rig.refresh() != "T01a" and rig.data().peer is None   # её `st.quo` поколения ещё не назвал
    rig.said(rig.quo(g=2))
    assert rig.refresh() == "T01a"
    assert rig.data().peer == form and rig.facts().members == Members(form)
    lone: Any = make(tmp_path / "lone", paired=False)
    assert lone.send(WP, QMem("a", 2, FORM.members)) == ""       # пары нет — слово не моё


def test_reader_with_real_keys_side(tmp_path: Path) -> None:
    base = keys_rig(tmp_path)
    rig = make(tmp_path, base=base)
    f = rig.facts()
    assert (f.pq, f.code_box, f.pkg) == (None, False, False)
    assert base.side.qkeys_in(word(poly=3)) is True
    rig.box = pkg(1, MF)
    f = rig.facts()
    assert f.pq == PeerQ(q_gen=3, qf=qf(3), thr=2, own=True, box=True) and (f.code_box, f.pkg) == (True, True)
    assert base.side.qkeys_in(word(m_gen=2, mf="dummymf2")) is True
    f = rig.facts()                                      # пакет у меня ещё прежнего `M`: ключи — прежнего поколения
    assert f.pq == PeerQ(q_gen=3, qf=qf(3), thr=2, own=True, box=True) and f.code_box is True
    rig.box = pkg(2, "dummymf2")
    f = rig.facts()
    assert f.pq == PeerQ(q_gen=0, qf="", thr=0, own=False, box=False) and f.code_box is True
    rig.box = None
    f = rig.facts()
    assert f.pq == PeerQ(q_gen=0, qf="", thr=0, own=False, box=False) and (f.code_box, f.pkg) == (False, False)
