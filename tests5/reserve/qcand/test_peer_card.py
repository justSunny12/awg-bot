"""test_peer_card.py — карточка «голоса о боте второй стороны» (`PeerCard`) над настоящим держателем машины
кандидата и чтения держателя для неё: срок решения, свой взгляд, помнимые слова шлюзов."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

from awgbot.agent.quorum.model import Ask, Confirm, Ensemble, Members, Timing
from awgbot.agent.reserve.fsm.views import CandView
from awgbot.agent.reserve.quorum.cand_blind import OwnEye
from awgbot.agent.reserve.quorum.cand_card import PeerCard
from awgbot.agent.reserve.quorum.cand_facts import CandCore
from awgbot.agent.reserve.quorum.cand_hold import CandHold, Need
from awgbot.agent.reserve.quorum.cand_model import CandData
from awgbot.agent.reserve.quorum.lead_moves import blind_limit
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.quorum.sock_model import OwnSeen
from awgbot.agent.reserve.res.model import CandidateCount, GatewayVoice
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.probe import Reply
from awgbot.agent.wire.quorum.words import QView
from tests5.kit import FakeClock, kernel_db
from tests5.reserve.qcand._make import FORM, NOW, inn
from tests5.reserve.qcand._reader import SES

T = Timing()
IFACE = probe_iface("a", "h")
ENS = (Ensemble(1, ("b", "a1", "a2")), None)             # голосующие о её сервере: мой сервер и её шлюзы
BOTH = frozenset({1, 2})
QUIET = CandView(state="quiet", taking=None, tie_since=None, code_open=False, code_since=None, code_by=None,
                 tries_left=0)


def mid(lo: float, hi: float) -> float:
    return (lo + hi) / 2


def view(w: str, n: int | None = None) -> QView:
    return QView(l="a", g=1, w=cast(Any, w), since=NOW, e=4, n=n)


def seen(**kw: Any) -> OwnSeen:
    base = OwnSeen(name=IFACE, l="a", target="h", view="uns", since=NOW, epoch=4, last=None, blind_s=0.0)
    return replace(base, **kw)


@dataclass
class Rig:
    clock: FakeClock
    hold: CandHold
    c: CandCore
    own: OwnSeen | None = None
    live: set[int] = field(default_factory=lambda: {1, 2})
    cv: CandView = QUIET
    asked: list[str] = field(default_factory=list)
    card: Any = None
    eye: Any = None
    steps: list[Any] = field(default_factory=list)

    # ── швы карточки ─────────────────────────────────────────────────────────
    def core(self, cur: Any) -> CandCore:
        return self.c

    def alive(self, slot: int) -> bool:
        return slot in self.live

    def _own(self, name: str) -> OwnSeen | None:
        self.asked.append(name)
        return self.own

    # ── шаги ─────────────────────────────────────────────────────────────────
    def mono(self) -> float:
        return float(self.clock.monotonic())

    def machine(self, own: str = "uns") -> "Rig":
        """Машина кандидата есть: свой взгляд назван, каналы обоих шлюзов открыты."""
        self.hold.apply("a", Need(side="a", me="b", timing=T, ens=ENS), cast(Any, own), BOTH, self.mono())
        return self

    def step(self, read: bool = False) -> None:
        """Шаги машины на этот миг; шлюзы отвечают на круг «не вижу». `read` — перед шагами читается карточка."""
        if read:
            self.card.peer()
        now = self.mono()
        for s in self.hold.steps(now):
            self.steps.append(s)
            if isinstance(s, Ask):
                for node in s.nodes:
                    self.hold.word(int(node[1:]), view("uns", n=s.n), now)

    def judge(self, hosting: bool = False) -> None:
        """Суждение о слепоте своего зонда, как его выносит сторона кандидата."""
        self.eye.look("a", hosting=hosting, up_s=T.up_s)

    def run(self, seconds: int, read: bool = False) -> None:
        for _ in range(seconds):
            self.step(read)
            self.clock.shift(seconds=1)


def make(tmp_path: Path, **kw: Any) -> Rig:
    """Принявший сервер пары (линия `b`): её линия — `a`, её состав — в снимке, её кворум включён её словом."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    clock = FakeClock()
    quo = StQuo(l="a", g=1, members=FORM.members, active=True, why=(), port=T.port, tm=T.digits())
    core = CandCore(d=CandData(peer=FORM), paired=True, side="a", mine="b", members=Members(FORM), quo=quo, own=T,
                    ses=SES, inn=inn())
    rig = Rig(clock=clock, hold=CandHold(mid, "h", "made", "gone"), c=replace(core, **kw))
    rig.hold.apply("a", None, "new", BOTH, rig.mono())   # линия известна: слова шлюзов помнятся и без машины
    rig.eye = OwnEye(rig._own, clock.monotonic)
    rig.card = PeerCard(kernel_db(tmp_path / "card.db"), cast(Any, rig), rig.hold, rig._own, cast(Any, rig),
                        clock.clock, clock.monotonic, view=lambda: rig.cv, blind=rig.eye.blind_since)
    return rig


# ── карточка ─────────────────────────────────────────────────────────────────
def test_without_a_pair_there_is_no_card(tmp_path: Path) -> None:
    rig = make(tmp_path, paired=False, side=None, mine=None)
    assert rig.card.peer() is None and rig.asked == []


def test_without_her_word_about_the_quorum_it_is_off_and_there_is_no_count(tmp_path: Path) -> None:
    rig = make(tmp_path, quo=None)
    rig.own = seen(blind_s=10_000.0)
    peer = rig.card.peer()
    assert (peer.active, peer.voters, peer.candidate, peer.blind_since) == (False, 3, None, None)


def test_the_own_view_is_raw_with_the_last_answer_of_her_leader(tmp_path: Path) -> None:
    rig = make(tmp_path)
    peer = rig.card.peer()
    assert (peer.my_view, peer.my_since, peer.yes, peer.yes_of) == ("new", None, 0, 0), "голосующего нет"
    rig.own = seen(view="sus", last=Reply("a", 1, 4, "lead", 9, 2, 3))
    peer = rig.card.peer()
    assert (peer.my_view, peer.my_since, peer.yes, peer.yes_of) == ("sus", NOW, 2, 3)
    assert set(rig.asked) == {IFACE}


def test_a_gateway_is_shown_by_its_word_only_while_its_channel_lives(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.hold.word(1, view("see"), rig.mono()) and rig.hold.word(2, view("uns"), rig.mono())
    rig.live = {1}
    assert rig.card.peer().gateways == (
        GatewayVoice(node="a1", slot=1, view="see", since=NOW, silent=False),
        GatewayVoice(node="a2", slot=2, view="new", since=None, silent=True))
    rig.live = {1, 2}
    rig.hold.forget()
    assert [g.silent for g in rig.card.peer().gateways] == [True, True], "слова нет — шлюз молчит"


def test_blindness_is_the_last_judgement_shown_only_with_her_quorum_on(tmp_path: Path) -> None:
    rig = make(tmp_path)
    limit = blind_limit(T.up_s)
    clock = rig.clock.clock
    rig.own = seen(blind_s=float(limit + 5))
    assert rig.card.peer().blind_since is None, "суждения ещё не было: секунды голосующего карточка сама не судит"
    rig.own = seen(blind_s=float(limit - 1))
    rig.judge()
    assert rig.card.peer().blind_since is None
    rig.own = seen(blind_s=float(limit + 5))
    rig.judge()
    assert rig.card.peer().blind_since == clock.moment(clock.now() - timedelta(seconds=limit + 5))
    assert rig.card.peer().my_view == "uns", "взгляд — как есть, слепота — отдельным полем"
    rig.judge(hosting=True)
    assert rig.card.peer().blind_since is None, "идёт приём её пользователей — не слепота"
    off = make(tmp_path / "off", quo=replace(rig.c.quo, active=False))
    off.own = seen(blind_s=float(limit + 5))
    off.judge()
    assert off.card.peer().blind_since is None


def test_no_voter_past_the_limit_is_blindness_from_when_it_went(tmp_path: Path) -> None:
    rig = make(tmp_path)
    limit = blind_limit(T.up_s)
    clock = rig.clock.clock
    rig.judge()
    rig.clock.shift(seconds=limit)
    rig.judge()
    assert rig.card.peer().blind_since == clock.moment(clock.now() - timedelta(seconds=limit))


def test_the_count_and_the_deadline_while_the_machine_counts(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.card.peer().candidate is None, "машины нет"
    rig.machine()
    assert rig.card.peer().candidate == CandidateCount(tie=False, see=0, no=1, deadline=None, own="uns")
    rig.run(3)
    snap = rig.hold.snap(rig.mono())
    assert snap is not None and snap.ripe is not None and snap.ripe > rig.mono()
    clock = rig.clock.clock
    want = clock.moment(clock.now() + timedelta(seconds=snap.ripe - rig.mono()))
    assert rig.card.peer().candidate == CandidateCount(tie=False, see=0, no=3, deadline=want, own="uns")
    rig.cv = replace(QUIET, tie_since=NOW)
    peer = rig.card.peer()
    assert peer.tie_since == NOW and peer.candidate.tie is True


def test_no_deadline_while_a_decision_runs(tmp_path: Path) -> None:
    rig = make(tmp_path).machine()
    for _ in range(int(T.up_s + T.hold_s) + 5):
        rig.step()
        if rig.hold.confirming():
            break
        rig.clock.shift(seconds=1)
    assert any(isinstance(s, Confirm) for s in rig.steps) and rig.hold.confirming()
    assert rig.card.peer().candidate.deadline is None


def test_reading_the_card_changes_neither_the_machine_nor_its_steps(tmp_path: Path) -> None:
    read, plain = make(tmp_path / "read").machine(), make(tmp_path / "plain").machine()
    read.own = plain.own = seen(blind_s=10_000.0)
    read.run(int(T.up_s + T.hold_s) + 5, read=True)
    plain.run(int(T.up_s + T.hold_s) + 5)
    assert read.steps == plain.steps and read.steps
    assert read.card.peer() == read.card.peer()


# ── чтения держателя ─────────────────────────────────────────────────────────
def test_the_snapshot_carries_the_ripe_moment_and_the_own_view(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.hold.snap(rig.mono()) is None
    made = rig.mono()
    rig.machine("sus")
    snap = rig.hold.snap(rig.mono())
    assert snap is not None and (snap.own, snap.ripe) == ("sus", None)
    rig.machine("uns")
    voted = rig.mono()
    rig.run(3)
    snap = rig.hold.snap(rig.mono())
    assert snap is not None and snap.own == "uns" and snap.ripe == max(voted + T.up_s, made + T.hold_s)


def test_views_is_a_copy_of_the_remembered_words(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.hold.views() == {}
    rig.hold.word(2, view("uns"), rig.mono())
    got = rig.hold.views()
    assert got == {2: view("uns")}
    got.clear()
    assert rig.hold.views() == {2: view("uns")}
