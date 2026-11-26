"""Держатель машины кандидата своей линии прямым вызовом: настоящая машина `agent/quorum.Candidate` за записывающей
обёрткой; общий держатель — буква ответчика."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, cast

import pytest

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Ensemble, Timing
from awgbot.agent.reserve.fsm.views import BackView, OutView
from awgbot.agent.reserve.quorum.cand_hold import CandHold
from awgbot.agent.reserve.quorum.qback_facts import QBackCore
from awgbot.agent.reserve.quorum.qback_machine import LOG_GONE, LOG_MADE, QBackMachine, need
from awgbot.agent.reserve.quorum.qback_model import QBackData
from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qback._make import FORM, NOW, body
from tests5.reserve.qback._side import LOGGER, codes, mid, qview

T = Timing()
BOTH = frozenset({1, 2})
NEXT = MembersForm("a", 2, ("a", "b", "a1", "a2", "a3"))
OUT = OutView(state="away", step="", episode="", epoch=0, since=None, due=None, kind=None, why=None,
              tg_checked=False)
BACK = BackView(state="idle", episode="", relay_until=None, forced=False, why=None, can_return=False,
                hold_until=None)
CORE = QBackCore(d=QBackData(), paired=True, side="a", out=OUT, back=BACK, jrn_e=4)


def quo(**kw: Any) -> StQuo:
    return replace(StQuo(l="a", g=1, members=FORM.members, active=True, why=(), port=T.port, tm=T.digits()), **kw)


@dataclass
class Made:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)
    args: list[tuple[Any, ...]] = field(default_factory=list)

    def of(self, name: str) -> list[tuple[Any, ...]]:
        return [a for n, a, _ in self.calls if n == name]


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> Made:
    box = Made()
    factory = quorum_api.candidate

    class Spy:
        def __init__(self, real: Any) -> None:
            self._real = real

        def __getattr__(self, name: str) -> Any:
            fn = getattr(self._real, name)

            def call(*a: Any, **kw: Any) -> Any:
                box.calls.append((name, a, kw))
                return fn(*a, **kw)
            return call

    def spied(*a: Any) -> Any:
        box.args.append(a)
        return Spy(factory(*a))
    monkeypatch.setattr(quorum_api, "candidate", spied)
    return box


def sync(m: QBackMachine, now: float = 0.0, *, c: QBackCore = CORE, said: StQuo | None = None,
         proposed: MembersForm | None = None, away: bool = True, own: str = "uns",
         live: frozenset[int] = BOTH, bare: bool = False) -> None:
    m.sync(c, None if bare else (said if said is not None else quo()), proposed, away, cast(Any, own), live, now)


# ── нужна ли машина ──────────────────────────────────────────────────────────
TERMS: dict[str, dict[str, Any]] = {
    "home": {"away": False},
    "no_word": {"bare": True},
    "switched_off": {"said": quo(active=False)},
    "no_members": {"said": quo(g=0, members=())},
    "bad_node": {"said": quo(members=("a", "b", "a1", "zz"))},
    "foreign_gateway": {"said": quo(members=("a", "b", "b1"))},
    "no_clone_server": {"said": quo(members=("a", "a1", "a2"))},
    "other_line": {"said": quo(l="b", members=("a", "b", "b1"))},
}


@pytest.mark.parametrize("term", sorted(TERMS))
def test_machine_needs_each_term(term: str, made: Made, caplog: pytest.LogCaptureFixture) -> None:
    """Без любого из условий машины нет и счёта нет; слово шлюза помнится и подаётся созданной позже."""
    caplog.set_level("DEBUG", logger=LOGGER)
    m = QBackMachine(mid)
    sync(m, 0.0, own="see")
    assert m.hold.exists() and m.seen(0.0) == Seen(y=1, v=3) and codes(caplog) == [LOG_MADE]
    sync(m, 1.0, own="see", **TERMS[term])
    assert not m.hold.exists() and m.seen(1.0) is None and m.hold.steps(1.0) == () and m.hold.deadline(1.0) is None
    assert not m.hold.confirming() and not m.hold.decided() and m.body(None, 1.0, lambda at: NOW) is None
    assert codes(caplog) == [LOG_MADE, LOG_GONE]
    assert m.hold.word(1, qview("uns"), 2.0) is True and m.hold.heard() == (1,)
    sync(m, 3.0, own="see")
    assert len(made.args) == 2 and ("a1", "uns", 3.0) in made.of("view_in")
    assert [s for s in m.hold.steps(3.0) if type(s).__name__ == "Ask"]         # помнимое «не вижу» открыло эпизод


def test_unpaired_holder_takes_no_words(made: Made) -> None:
    m = QBackMachine(mid)
    for less in (replace(CORE, paired=False), replace(CORE, side=None)):
        sync(m, 0.0)
        assert m.hold.exists() and m.hold.word(1, qview("uns"), 0.0) is True
        sync(m, 1.0, c=less)
        assert not m.hold.exists() and m.hold.word(2, qview("uns"), 1.0) is False
        assert need(less, quo(), None, True) is None
    assert need(CORE, quo(), None, True) is not None and made.args


def test_machine_is_made_as_the_leader_of_the_line_counts(made: Made) -> None:
    """Линия своя, свой узел — свой сервер, лидер — узел второго сервера, цифры — из своего слова."""
    m = QBackMachine(mid)
    said = quo(tm=replace(T, up_s=T.up_s + 5).digits(), port=T.port + 1)
    sync(m, 7.0, said=said)
    assert made.args == [("a", "a", Timing.of(said.tm, said.port), mid, 7.0)]
    assert made.of("set_members") == [(Ensemble(1, ("a", "a1", "a2")), None, 7.0)]
    assert made.of("set_own") == [("uns", 7.0)]
    sync(m, 8.0, said=said)
    assert len(made.args) == 1 and len(made.of("set_members")) == 1       # без перемен входов машине нет
    sync(m, 9.0)                                                          # цифры сменились — машина новая
    assert len(made.args) == 2 and made.args[1][2] == T


def test_proposed_members_count_only_while_newer(made: Made) -> None:
    """Предложенный состав — вторым ансамблем, пока он той же линии и новее действующего."""
    m = QBackMachine(mid)
    sync(m, 0.0, proposed=NEXT)
    both = (Ensemble(1, ("a", "a1", "a2")), Ensemble(2, ("a", "a1", "a2", "a3")), 0.0)
    assert made.of("set_members") == [both]
    sync(m, 1.0, proposed=replace(NEXT, g=1))                             # не новее действующего
    assert made.of("set_members")[-1] == (Ensemble(1, ("a", "a1", "a2")), None, 1.0)
    sync(m, 2.0, proposed=NEXT)
    sync(m, 3.0, proposed=MembersForm("b", 2, ("a", "b", "b1")))          # не своей линии
    assert made.of("set_members")[-1] == (Ensemble(1, ("a", "a1", "a2")), None, 3.0)
    assert len(made.args) == 1                                            # смена ансамблей машину не пересоздаёт
    sync(m, 4.0, proposed=MembersForm("a", 2, ("a", "a1")))               # без узла клона счёта нет вовсе
    assert not m.hold.exists()


def test_body_carries_the_count_after_the_step() -> None:
    m = QBackMachine(mid)
    sync(m, 0.0, own="see")
    b = m.body(None, 0.0, lambda at: NOW)
    assert b is not None and b == body(None, tally=b.tally, no_since=None)
    assert (b.tally.yes, b.tally.no, b.tally.silent) == (("a",), (), ("a1", "a2"))


# ── общий держатель: буква ответчика ─────────────────────────────────────────
@pytest.mark.parametrize("target, other", [("r", "h"), ("h", "r")])
def test_holder_takes_words_about_its_target_only(target: str, other: str) -> None:
    hold = CandHold(mid, cast(Any, target), "x_made", "x_gone")
    hold.apply("a", None, "uns", BOTH, 0.0)
    word: QView = qview("uns")
    assert hold.word(1, replace(word, t=cast(Any, other)), 1.0) is False and hold.heard() == ()
    assert hold.word(1, replace(word, t=cast(Any, target)), 1.0) is True and hold.heard() == (1,)
    assert hold.word(1, replace(word, t=cast(Any, target), l="b"), 1.0) is False
    assert hold.tally(1.0) is None
