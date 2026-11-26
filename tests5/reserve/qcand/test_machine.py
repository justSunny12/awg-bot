"""test_machine.py — держатель машины кандидата прямым вызовом: настоящая машина `agent/quorum.Candidate` за
записывающей обёрткой (входы машине видны тесту, поведение — её собственное)."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, cast

import pytest

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Ask, Confirm, Ensemble, Members, Rel, Timing
from awgbot.agent.reserve.quorum.cand_facts import CandCore
from awgbot.agent.reserve.quorum.cand_machine import CandMachine, wanted
from awgbot.agent.reserve.quorum.cand_model import CandData
from awgbot.agent.reserve.quorum.qback_machine import QBackMachine
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.probe import ProbeInfo
from awgbot.agent.wire.quorum.words import QView
from awgbot.proto.types import Moment
from tests5.reserve.qcand._make import FORM, NOW, at, inn
from tests5.reserve.qcand._reader import SES

T = Timing()
NEXT = MembersForm("a", 2, ("a", "b", "a1", "a2", "a3"))
BOTH = frozenset({1, 2})


def mid(lo: float, hi: float) -> float:
    return (lo + hi) / 2


def quo(**kw: Any) -> StQuo:
    return replace(StQuo(l="a", g=1, members=FORM.members, active=True, why=(), port=T.port, tm=T.digits()), **kw)


def core(d: CandData | None = None, **kw: Any) -> CandCore:
    data = d if d is not None else CandData(peer=FORM)
    base = CandCore(d=data, paired=True, side="a", mine="b",
                    members=Members(data.peer) if data.peer is not None else None, quo=quo(), own=T, ses=SES,
                    inn=inn())
    return replace(base, **kw)


def view(w: str, n: int | None = None, **kw: Any) -> QView:
    word: Any = QView(l="a", g=1, w=cast(Any, w), since=NOW, e=4, n=n)
    return cast(QView, replace(word, **kw))


class _Spy:
    """Настоящая машина с записью входов."""

    def __init__(self, real: Any, calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]]) -> None:
        self._real = real
        self._calls = calls

    def __getattr__(self, name: str) -> Any:
        fn = getattr(self._real, name)

        def call(*a: Any, **kw: Any) -> Any:
            self._calls.append((name, a, kw))
            return fn(*a, **kw)
        return call


@dataclass
class Made:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)
    args: list[tuple[Any, ...]] = field(default_factory=list)
    real: list[Any] = field(default_factory=list)

    def of(self, name: str) -> list[tuple[Any, ...]]:
        return [a for n, a, _ in self.calls if n == name]


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> Made:
    box = Made()
    factory = quorum_api.candidate

    def spied(*a: Any) -> Any:
        box.args.append(a)
        box.real.append(factory(*a))
        return _Spy(box.real[-1], box.calls)
    monkeypatch.setattr(quorum_api, "candidate", spied)
    return box


def run(m: CandMachine, c: CandCore, *, start: float, until: float, own: str = "uns",
        live: frozenset[int] = BOTH, says: dict[int, QView] | None = None) -> list[tuple[float, Any]]:
    """Секунда за секундой: сверка, шаги машины; шлюзы отвечают на каждый круг своим словом."""
    words = {1: view("uns"), 2: view("uns")} if says is None else says
    out: list[tuple[float, Any]] = []
    t = float(start)
    while t <= until:
        m.sync(c, cast(Any, own), live, t)
        for step in m.hold.steps(t):
            out.append((t, step))
            if isinstance(step, Ask):
                for node in step.nodes:
                    slot = int(node[1:])
                    if slot in words:
                        assert m.hold.word(slot, replace(words[slot], n=step.n), t)
        t += 1.0
    return out


def first(steps: list[tuple[float, Any]], kind: type) -> float | None:
    return next((t for t, s in steps if isinstance(s, kind)), None)


# ── нужна ли машина ──────────────────────────────────────────────────────────
TERMS: dict[str, dict[str, Any]] = {
    "unpaired": {"paired": False},
    "no_side": {"side": None},
    "no_mine": {"mine": None},
    "no_members": {"members": None},
    "me_out": {"members": Members(MembersForm("a", 1, ("a", "a1", "a2")))},
    "no_word": {"quo": None},
    "word_off": {"quo": quo(active=False)},
    "digits": {"quo": quo(tm=replace(T, up_s=T.up_s + 1).digits())},
    "release": {"ses": replace(SES, line_peer="a")},
    "her_reason": {"quo": quo(why=("release",))},
    "hosting": {"inn": inn("opening")},
}


@pytest.mark.parametrize("term", sorted(TERMS))
def test_wanted_each_term(term: str, made: Made) -> None:
    m = CandMachine(mid)
    full = core()
    assert wanted(full)
    m.sync(full, "see", BOTH, 0.0)
    assert m.hold.exists()
    less = core(**TERMS[term])
    assert not wanted(less)
    m.sync(less, "see", BOTH, 1.0)
    assert not m.hold.exists() and m.hold.steps(1.0) == () and m.hold.deadline(1.0) is None
    assert not m.hold.confirming() and not m.hold.decided()
    # передача пользователей идёт — приёма уже нет: машина нужна
    assert wanted(core(inn=inn("relaying")))


def test_recreated_on_side_or_digits_only(made: Made) -> None:
    m = CandMachine(mid)
    c = core()
    steps = run(m, c, start=0, until=2, own="sus")
    steps += run(m, c, start=3, until=4)
    steps += run(m, c, start=5, until=7, live=frozenset({1, 2, 3}))
    steps += run(m, core(CandData(peer=FORM, peer_next=NEXT)), start=8, until=T.hold_s + 5,
                 live=frozenset({1, 2, 3}))
    assert len(made.args) == 1 and made.args[0] == ("a", "b", T, mid, 0.0)
    took = first(steps, Confirm)
    # запрет подтверждения идёт от первого создания: смена взгляда, каналов и ансамблей его не начинает заново
    assert took is not None and T.hold_s <= took <= T.hold_s + 1
    own = replace(T, up_s=T.up_s + 1)
    m.sync(core(own=own, quo=quo(tm=own.digits())), "uns", BOTH, 100.0)
    assert len(made.args) == 2 and made.args[1][2] == own and made.args[1][4] == 100.0
    form = MembersForm("b", 1, ("a", "b", "b1", "b2"))
    other = core(CandData(peer=form), side="b", mine="a", own=own,
                 quo=quo(l="b", members=form.members, tm=own.digits()))
    m.sync(other, "uns", BOTH, 101.0)
    assert len(made.args) == 3 and made.args[2][:2] == ("b", "a")
    m.sync(other, "see", frozenset({1}), 102.0)
    assert len(made.args) == 3


def test_ensembles_active_and_proposed(made: Made) -> None:
    m = CandMachine(mid)
    active = Ensemble(1, ("b", "a1", "a2"))
    m.sync(core(), "see", BOTH, 0.0)
    assert made.of("set_members") == [(active, None, 0.0)]
    m.sync(core(), "see", BOTH, 1.0)
    assert len(made.of("set_members")) == 1
    both = core(CandData(peer=FORM, peer_next=NEXT))
    m.sync(both, "see", BOTH, 2.0)
    m.sync(both, "see", BOTH, 3.0)
    assert made.of("set_members")[1:] == [(active, Ensemble(2, ("b", "a1", "a2", "a3")), 2.0)]
    m.sync(core(CandData(peer=NEXT)), "see", BOTH, 4.0)
    assert made.of("set_members")[2:] == [(Ensemble(2, ("b", "a1", "a2", "a3")), None, 4.0)]
    assert len(made.args) == 1


@pytest.mark.parametrize("data", [
    CandData(peer=MembersForm("a", 1, ("b", "a1", "a2"))),
    CandData(peer=FORM, peer_next=MembersForm("a", 2, ("b", "a1", "a2"))),
])
def test_bad_members_no_machine(data: CandData, made: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(), "see", BOTH, 0.0)
    assert m.hold.exists()
    c = core(data)
    assert wanted(c)
    m.sync(c, "see", BOTH, 1.0)
    assert not m.hold.exists() and m.hold.gw_live() == ()


# ── слова шлюзов ─────────────────────────────────────────────────────────────
def test_word_kept_without_machine_and_replayed(made: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(quo=quo(active=False)), "see", frozenset({1}), 0.0)
    assert not m.hold.exists()
    assert m.hold.word(1, view("uns"), 1.0)
    m.sync(core(), "see", frozenset({1}), 2.0)
    assert m.hold.exists()
    (args, kw), = [(a, k) for n, a, k in made.calls if n == "view_in"]
    assert args == ("a1", "uns", 2.0) and kw.get("n") is None and kw["since"] == NOW and kw["e"] == 4
    asks = [s for s in m.hold.steps(2.0) if isinstance(s, Ask)]
    assert [s.nodes for s in asks] == [("a1",)]
    # без помнимого слова при своём «вижу» эпизода нет
    quiet = CandMachine(mid)
    quiet.sync(core(), "see", frozenset({1}), 2.0)
    assert quiet.hold.steps(2.0) == ()


def test_word_replayed_to_node_entering_ensembles(made: Made) -> None:
    m = CandMachine(mid)
    live = frozenset({1, 2, 3})
    m.sync(core(), "see", live, 0.0)
    assert m.hold.word(3, view("uns"), 1.0)                    # узел пока вне ансамблей: машина слова не слушает
    assert m.hold.steps(1.0) == ()
    m.sync(core(CandData(peer=FORM, peer_next=NEXT)), "see", live, 2.0)
    assert [a for n, a, k in made.calls if n == "view_in" and a[2] == 2.0] == [("a3", "uns", 2.0)]
    assert any(isinstance(s, Ask) for s in m.hold.steps(2.0))
    assert len(made.args) == 1


def test_word_forgotten_when_channel_closes(made: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(), "see", BOTH, 0.0)
    assert m.hold.word(1, view("see"), 1.0) and m.hold.gw_sees()
    m.sync(core(), "see", frozenset({2}), 2.0)
    assert ("a1", False, 2.0) in made.of("channel") and not m.hold.gw_sees()
    seen = len([1 for n, _, _ in made.calls if n == "view_in"])
    m.sync(core(), "see", BOTH, 3.0)
    assert not m.hold.gw_sees()
    assert made.of("channel")[-1] == ("a1", True, 3.0)
    assert len([1 for n, _, _ in made.calls if n == "view_in"]) == seen
    # без машины слово закрывшегося канала тоже уходит
    m.sync(core(quo=None), "see", BOTH, 4.0)
    assert m.hold.word(2, view("see"), 5.0)
    m.sync(core(quo=None), "see", frozenset(), 6.0)
    m.sync(core(), "see", BOTH, 7.0)
    assert not m.hold.gw_sees() and m.hold.steps(7.0) == ()


def test_word_filters(made: Made) -> None:
    m = CandMachine(mid)
    assert not m.hold.word(1, view("uns"), 0.0)                # сверки ещё не было: линия не известна
    m.sync(core(), "see", BOTH, 0.0)
    assert not m.hold.word(1, view("uns", l="b"), 1.0)
    assert not m.hold.word(1, view("uns", t="r"), 1.0)
    assert not m.hold.word(0, view("uns"), 1.0) and not m.hold.word(99, view("uns"), 1.0)
    assert made.of("view_in") == [] and m.hold.steps(1.0) == ()
    m.sync(core(paired=False, side=None, mine=None), "see", BOTH, 2.0)
    assert not m.hold.word(1, view("uns"), 3.0)
    m.sync(core(), "see", BOTH, 4.0)
    assert made.of("view_in") == [] and m.hold.steps(4.0) == ()
    assert m.hold.word(1, view("uns", n=7), 5.0)
    (args, kw), = [(a, k) for n, a, k in made.calls if n == "view_in"]
    assert args == ("a1", "uns", 5.0) and kw["n"] == 7


def test_channel_only_on_change(made: Made) -> None:
    m = CandMachine(mid)
    c = core()
    m.sync(c, "see", frozenset({1}), 0.0)
    m.sync(c, "see", frozenset({1}), 1.0)
    m.sync(c, "see", frozenset({1, 7}), 2.0)              # слот вне ансамблей машине не называется
    assert made.of("channel") == [("a1", True, 0.0)]
    m.sync(c, "see", BOTH, 3.0)
    m.sync(c, "see", frozenset({2}), 4.0)
    m.sync(c, "see", frozenset({2}), 5.0)
    assert made.of("channel")[1:] == [("a2", True, 3.0), ("a1", False, 4.0)]
    assert m.hold.word(1, view("see"), 6.0)                    # слово открыло канал узла у машины само
    m.sync(c, "see", BOTH, 7.0)
    assert len(made.of("channel")) == 3
    m.sync(c, "see", frozenset({2}), 8.0)
    assert made.of("channel")[3:] == [("a1", False, 8.0)]


def test_own_only_on_change(made: Made) -> None:
    m = CandMachine(mid)
    c = core()
    m.sync(c, "see", BOTH, 0.0)
    m.sync(c, "see", BOTH, 1.0)
    assert made.of("set_own") == [("see", 0.0)]
    m.sync(c, "uns", BOTH, 2.0)
    m.sync(c, "uns", frozenset({1}), 3.0)
    assert made.of("set_own") == [("see", 0.0), ("uns", 2.0)]


# ── чтения шва ───────────────────────────────────────────────────────────────
def test_gw_sees(made: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(), "uns", BOTH, 0.0)
    assert not m.hold.gw_sees()
    assert m.hold.word(1, view("uns"), 1.0) and not m.hold.gw_sees()
    assert m.hold.word(1, view("see"), 2.0) and m.hold.gw_sees()
    assert m.hold.word(1, view("held"), 3.0) and m.hold.gw_sees()
    assert m.hold.word(1, view("sus"), 4.0) and not m.hold.gw_sees()
    assert m.hold.word(3, view("see"), 5.0) and not m.hold.gw_sees()        # канал слота живым не назван
    assert m.hold.word(2, view("see"), 6.0) and m.hold.gw_sees()
    m.sync(core(quo=None), "uns", BOTH, 7.0)                      # слово помнится, а машины нет
    assert not m.hold.gw_sees()
    m.sync(core(), "uns", BOTH, 8.0)
    assert m.hold.gw_sees()
    m.sync(core(), "uns", frozenset({1}), 9.0)
    assert not m.hold.gw_sees()


def test_gw_live_order_and_no_server(made: Made) -> None:
    m = CandMachine(mid)
    form = MembersForm("a", 1, ("a", "b", "a2", "a1", "a3"))
    c = core(CandData(peer=form, peer_next=MembersForm("a", 2, ("a", "b", "a2", "a1", "a3", "a4"))))
    m.sync(c, "see", frozenset({1, 2, 4}), 0.0)
    assert m.hold.gw_live() == ("a2", "a1")
    m.sync(c, "see", frozenset({3}), 1.0)
    assert m.hold.gw_live() == ("a3",)
    m.sync(c, "see", frozenset(), 2.0)
    assert m.hold.gw_live() == ()
    m.sync(core(quo=None), "see", BOTH, 3.0)
    assert m.hold.gw_live() == ()


def test_hold_mark(made: Made) -> None:
    m = CandMachine(mid)
    assert not m.hold.hold_mark(0.0)
    c = core()
    assert run(m, c, start=0, until=99, own="see", says={}) == []
    assert m.hold.hold_mark(100.0) and made.of("held_sent") == [(100.0,)]
    steps = run(m, c, start=100, until=100 + T.hold_s + 5)
    took = first(steps, Confirm)
    assert took is not None and 100 + T.hold_s <= took <= 101 + T.hold_s
    assert not m.hold.hold_mark(took) and len(made.of("held_sent")) == 1       # своё «нет»: удержания нет
    # без отметки то же решение созрело бы по окну «нет»
    plain = CandMachine(mid)
    run(plain, c, start=0, until=99, own="see", says={})
    took = first(run(plain, c, start=100, until=100 + T.hold_s + 5), Confirm)
    assert took is not None and 100 + T.up_s <= took <= 101 + T.up_s and T.up_s + 1 < T.hold_s


def test_body_fields(made: Made) -> None:
    def wall(moment: float) -> Moment:
        return Moment(f"wall {moment:.1f}")

    m = CandMachine(mid)
    assert m.body(None, 0.0, wall) is None
    run(m, core(), start=0, until=20)
    real = made.real[-1]
    body = m.body(None, 20.0, wall)
    assert body is not None and body.step is None
    assert body.tally.no == ("b", "a1", "a2") and body.tally.yes == () and body.tally.silent == ()
    since = real.no_since(20.0)
    assert since is not None and body.no_since == wall(since)
    assert (body.confirming, body.decided, body.tie, body.tie_since) == (False, False, False, None)
    assert (body.info, body.info_by) == (None, None)
    step = Rel(("a1",))
    again = m.body(step, 20.0, wall)
    assert again is not None and again.step is step

    four = MembersForm("a", 1, ("a", "b", "a1", "a2", "a3"))
    early, late = ProbeInfo(hs=3, flow=True, at=at(5)), ProbeInfo(hs=1, flow=False, at=at(9))
    tied = CandMachine(mid)
    run(tied, core(CandData(peer=four)), start=0, until=20, live=frozenset({1, 2, 3}),
        says={1: view("uns"), 2: view("see", i=early), 3: view("see", i=late)})
    real = made.real[-1]
    body = tied.body(None, 20.0, wall)
    assert body is not None
    assert body.tally.yes == ("a2", "a3") and body.tally.no == ("b", "a1")
    assert body.tie and body.no_since is None
    since = real.tie_since(20.0)
    assert since is not None and body.tie_since == wall(since)
    assert (body.info, body.info_by) == (late, "a3")


def test_pass_through_without_machine(made: Made) -> None:
    m = CandMachine(mid)
    m.hold.take_ok("a1", 1, 0.0)
    m.hold.take_no("a1", 1, "seen", 0.0)
    m.hold.drop(0.0)
    assert made.calls == []
    m.sync(core(), "uns", BOTH, 0.0)
    m.hold.take_ok("a1", 1, 1.0)
    m.hold.take_no("a2", 2, "lapsed", 1.0)
    m.hold.drop(1.0)
    assert made.of("take_ok") == [("a1", 1, 1.0)] and made.of("take_no") == [("a2", 2, "lapsed", 1.0)]
    assert made.of("drop") == [(1.0,)]
    at_ = m.hold.deadline(1.0)
    assert at_ is not None and at_ == made.real[-1].deadline(1.0)


def test_forget(made: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(), "see", BOTH, 0.0)
    assert m.hold.word(1, view("see"), 1.0) and m.hold.exists() and m.hold.gw_sees() and m.hold.gw_live() == ("a1", "a2")
    m.hold.forget()
    assert not m.hold.exists() and not m.hold.gw_sees() and m.hold.gw_live() == () and m.hold.steps(2.0) == ()
    assert not m.hold.word(1, view("uns"), 2.0)                # линии больше нет
    m.sync(core(), "see", frozenset(), 3.0)
    assert m.hold.exists() and len(made.args) == 2
    assert made.of("view_in") == [("a1", "see", 1.0)] and not m.hold.gw_sees() and m.hold.gw_live() == ()


def test_snap_reads_once_what_body_read_one_by_one(made: Made) -> None:
    m = CandMachine(mid)
    assert m.hold.snap(0.0) is None
    four = MembersForm("a", 1, ("a", "b", "a1", "a2", "a3"))
    early, late = ProbeInfo(hs=3, flow=True, at=at(5)), ProbeInfo(hs=1, flow=False, at=at(9))
    run(m, core(CandData(peer=four)), start=0, until=20, live=frozenset({1, 2, 3}),
        says={1: view("uns"), 2: view("see", i=early), 3: view("see", i=late)})
    real = made.real[-1]
    made.calls.clear()
    snap = m.hold.snap(20.0)
    assert snap is not None
    assert [n for n, _, _ in made.calls] == ["tally", "no_since", "tie_since", "infos", "confirming", "decided",
                                             "is_tie", "ripe_at"]
    assert snap.ripe == real.ripe_at(20.0) and snap.own == "uns"
    assert snap.tally == real.tally(20.0) and snap.no_since == real.no_since(20.0)
    assert snap.tie_since == real.tie_since(20.0) and snap.infos == real.infos()
    assert (snap.confirming, snap.decided, snap.tie) == (real.confirming(), real.decided(), real.is_tie(20.0))
    assert snap.tie and snap.tie_since is not None                # сценарий с ничьей: моменты не пустые


@pytest.mark.parametrize("cls", [CandMachine, QBackMachine])
def test_machines_hold_the_holder_without_inheriting(cls: type) -> None:
    assert cls.__mro__ == (cls, object)
