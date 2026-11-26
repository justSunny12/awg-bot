"""test_side_words.py — входы стороны кандидата: слова канала пары о её линии, отказ её лидера, слова шлюзов основы."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from awgbot.agent.reserve.quorum.cand_model import CandData
from awgbot.agent.reserve.quorum.cand_table import NO, WP
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QMem, QMemOk, QRel, QState, QTakeNo, QTakeOk
from tests5.reserve.qcand._make import FORM, taken
from tests5.reserve.qcand._side import IFACE, T, make, qview

MEM = QMem(l="a", g=1, members=FORM.members)


def _state(e: int = 6, **kw: Any) -> QState:
    fields: dict[str, Any] = {"l": "a", "e": e, "holder": "peer", "r": "follower"}
    fields.update(kw)
    return QState(**fields)


# ── её состав ────────────────────────────────────────────────────────────────
def test_qmem_answered_after_disk(tmp_path: Path) -> None:
    rig = make(tmp_path, data=CandData())
    assert rig.side.pair_word(MEM)
    assert rig.rules() == ["T01"]
    assert rig.paired("qmem_ok") == [QMemOk(l="a", g=1)]
    disk, said = rig.at("disk"), rig.at("pair")
    held = rig.log[disk][2]
    assert disk < said and FORM in (held.peer, held.peer_next)
    assert rig.machine.hold.exists()                                   # состав дошёл до машины тем же входом


def test_qmem_repeat_answered_again(tmp_path: Path) -> None:
    rig = make(tmp_path, data=CandData())
    assert rig.side.pair_word(MEM) and rig.side.pair_word(MEM)
    assert rig.rules() == ["T01"]
    assert rig.paired("qmem_ok") == [QMemOk(l="a", g=1)] * 2
    assert len([x for x in rig.log if x[0] == "disk"]) == 1


def test_older_qmem_not_answered(tmp_path: Path) -> None:
    newer = MembersForm("a", 3, FORM.members)
    rig = make(tmp_path, data=CandData(peer=newer))
    assert rig.side.pair_word(QMem(l="a", g=2, members=FORM.members))
    assert rig.rules() == [] and rig.paired("qmem_ok") == [] and rig.data().peer == newer
    assert rig.side.pair_word(QMem(l="a", g=3, members=FORM.members))
    assert rig.paired("qmem_ok") == [QMemOk(l="a", g=3)]


def test_qmem_disk_failure_no_answer_then_answer(tmp_path: Path) -> None:
    rig = make(tmp_path, data=CandData())
    rig.disk_fail = True
    assert rig.side.pair_word(MEM)
    assert rig.rules() == ["T01"] and rig.paired("qmem_ok") == []
    rig.disk_fail = False
    assert rig.side.pair_word(MEM)
    assert rig.rules() == ["T01"]
    assert rig.paired("qmem_ok") == [QMemOk(l="a", g=1)] and rig.at("disk") < rig.at("pair")


# ── слово её лидера ──────────────────────────────────────────────────────────
def test_qstate_answer(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.side.pair_word(_state(6))
    assert rig.rules() == ["Q01"] and rig.data().line_e == 7
    assert rig.paired("qstate") == [QState(l="a", e=7, holder="peer", r="follower")]
    disk, known, said = rig.at("disk"), rig.at("epoch_in", 7), rig.at("pair")
    assert disk < known < said and rig.log[disk][2].line_e == 7
    assert rig.voter.fact == 7
    # отметка не убывает: слово с меньшей эпохой отвечается ею же
    assert rig.side.pair_word(_state(2))
    assert rig.paired("qstate")[-1].e == 7
    # голосующего нет — слово всё равно идёт
    bare = make(tmp_path / "bare")
    bare.voter.there = False
    assert bare.side.pair_word(_state(6))
    assert bare.paired("qstate") == [QState(l="a", e=7, holder="peer", r="follower")] and not bare.has("epoch_in")
    # диск отказал — слова нет; повтор её лидера отвечается
    wet = make(tmp_path / "wet")
    wet.disk_fail = True
    assert wet.side.pair_word(_state(6))
    assert wet.paired("qstate") == [] and not wet.has("disk")
    wet.disk_fail = False
    assert wet.side.pair_word(_state(6))
    assert [w.e for w in wet.paired("qstate")] == [7]


def test_qstate_refused_while_deciding(tmp_path: Path) -> None:
    rig = make(tmp_path, data=taken("confirm"))
    assert rig.side.pair_word(_state(6))
    assert rig.rules() == [] and rig.paired("qstate") == [] and not rig.has("epoch_in")
    assert [ev.kind for ev in rig.sent] == [WP]


def test_foreign_words_return_false(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert not rig.side.pair_word(QMem(l="b", g=5, members=("a", "b", "b1")))
    assert not rig.side.pair_word(_state(6, l="b"))
    assert not rig.side.pair_word(_state(6, holder="self"))
    assert not rig.side.guest_word(1, QTakeOk(l="b", e=4, n=1))
    assert not rig.side.guest_word(1, QTakeNo(l="b", e=4, n=1, why="seen"))
    assert not rig.side.guest_word(1, qview("uns", l="b"))
    assert not rig.side.guest_word(99, QTakeOk(l="a", e=4, n=1))
    rig.unpair()
    assert not rig.side.pair_word(MEM) and not rig.side.pair_word(_state(6))
    assert not rig.side.guest_word(1, QTakeOk(l="a", e=4, n=1))
    assert not rig.side.guest_word(1, qview("uns"))
    assert rig.sent == [] and rig.paired("qmem_ok") == [] and rig.paired("qstate") == []


def test_ask_no_reaches_table(tmp_path: Path) -> None:
    rig = make(tmp_path, data=taken("ask", asked=True))
    rig.side.ask_no(AskNo("busy"))
    t = rig.data().taking
    assert rig.rules() == ["T38b"] and t is not None and t.busy == 1 and t.stage == "ask"
    rig.side.ask_no(AskNo("quorum"))
    t = rig.data().taking
    assert rig.rules() == ["T38b", "T38q"] and t is not None and t.stage == "points"
    assert [ev.kind for ev in rig.sent] == [NO, NO]


# ── слова шлюзов основы ──────────────────────────────────────────────────────
def test_qview_feeds_machine_and_turns_at_once(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.voter.view = "see"
    rig.side.due()
    assert not rig.gw("qask")                                     # свой взгляд «вижу»: эпизода нет
    assert rig.side.guest_word(1, qview("uns"))
    assert [s for s, _ in rig.gw("qask")] == [1, 2]               # круг — тем же входом, часы не шли
    assert rig.sent == []


def test_take_ok_reaches_table_and_machine(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    t = rig.data().taking
    assert t is not None
    assert rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    # подтвердивший и свой голос — большинство из трёх: машина решает тем же входом
    assert rig.rules()[-2:] == ["G01", "T06t"]
    t = rig.data().taking
    assert t is not None and t.ok == ("a1",) and t.stage == "ask"
    assert rig.machine.hold.decided()


def test_take_no_of_unconfirmed_node_reaches_machine(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    t = rig.data().taking
    assert t is not None
    for slot in (1, 2):
        assert rig.side.guest_word(slot, QTakeNo(l="a", e=t.e, n=t.n, why="seen"))
    # строка отказов не подтверждавших не видела, а машина сняла решение раньше срока подтверждения
    assert "T12" in rig.rules() or rig.run(T.confirm_s - 4, until=lambda: "T12" in rig.rules())
    assert "G02" not in rig.rules() and rig.data().taking is None and not rig.machine.hold.confirming()


def test_take_reply_of_other_epoch_not_given_to_machine(tmp_path: Path) -> None:
    rig = make(tmp_path)
    calls: list[tuple[Any, ...]] = []
    take_ok, take_no = rig.machine.hold.take_ok, rig.machine.hold.take_no

    def ok(*a: Any) -> None:
        calls.append(("ok", *a[:2]))
        take_ok(*a)

    def no(*a: Any) -> None:
        calls.append(("no", *a[:3]))
        take_no(*a)
    rig.machine.hold.take_ok, rig.machine.hold.take_no = ok, no
    assert rig.side.guest_word(1, QTakeOk(l="a", e=4, n=1))       # решения в строке нет
    assert calls == []
    rig.decide()
    t = rig.data().taking
    assert t is not None
    assert rig.side.guest_word(1, QTakeOk(l="a", e=t.e + 3, n=t.n))
    assert rig.side.guest_word(2, QTakeNo(l="a", e=t.e - 1, n=t.n, why="epoch"))
    assert calls == [] and rig.rules()[-1] == "T06"
    assert rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    assert rig.side.guest_word(2, QTakeNo(l="a", e=t.e, n=t.n, why="lapsed"))
    assert calls[:2] == [("ok", "a1", t.n), ("no", "a2", t.n, "lapsed")]


def test_word_without_channel_does_not_lock_queue(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    rig.live.discard(1)                                           # гостевого канала шлюза больше нет
    assert rig.run(T.confirm_s + 6, until=lambda: "T12" in rig.rules())
    assert rig.waiting() == 2
    rig.pump()
    assert rig.gw("qrel") == [(2, QRel(l="a", e=4))]              # слово второму шлюзу стояло следом
    assert rig.waiting() == 0
    tried = [x[1] for x in rig.log if x[0] == "gw" and isinstance(x[2], QRel)]
    assert tried == [1, 2]


def test_unpaired_forgets(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    assert rig.voter.epoch == 5 and rig.machine.hold.exists()
    rig.side.unpaired()
    assert not rig.machine.hold.exists() and not rig.machine.hold.gw_sees() and rig.machine.hold.gw_live() == ()
    assert not rig.machine.hold.word(1, qview("see"), rig.clock.monotonic())
    assert rig.side.wait_s() is None
    # отметка «поднимал» снята вместе с парой: строка очищена — отката своим входом нет
    assert rig.send("unpair") == "T50"
    rig.side.due()
    assert not rig.has("rollback") and rig.voter.epoch == 5
    # без удаления пары та же очистка строки голосующего откатывает
    other = make(tmp_path / "kept").decide()
    assert other.send("unpair") == "T50"
    other.side.due()
    assert other.has("rollback") and other.voter.epoch == 4


_ = IFACE
