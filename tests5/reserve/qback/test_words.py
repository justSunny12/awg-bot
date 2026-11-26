"""Сторона кандидата своей линии: слова своих шлюзов, таблица слов, ничья о клоне, замки и швы, читатель фактов."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Tie
from awgbot.agent.reserve.quorum.qback_facts import QBackCore
from awgbot.agent.reserve.quorum.qback_model import QBackData, QBackFacts
from awgbot.agent.reserve.quorum.qback_side import qback_routes
from awgbot.agent.reserve.quorum.qback_table import TB
from awgbot.agent.reserve.quorum.qback_turn import LOG_TIE
from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.wire.quorum.words import QTakeNo, QTakeOk, QView
from tests5.reserve.qback._make import taken
from tests5.reserve.qback._side import LOGGER, T, WIDE, Rig, codes, make, qview

SEES = {3: "see"}


@pytest.fixture
def taken_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple[Any, ...]]]:
    """Ответы шлюзов, дошедшие до настоящей машины."""
    calls: list[tuple[str, tuple[Any, ...]]] = []
    factory = quorum_api.candidate

    class Spy:
        def __init__(self, real: Any) -> None:
            self._real = real

        def __getattr__(self, name: str) -> Any:
            fn = getattr(self._real, name)
            if name not in ("take_ok", "take_no"):
                return fn

            def call(*a: Any, **kw: Any) -> Any:
                calls.append((name, a[:2]))
                return fn(*a, **kw)
            return call

    monkeypatch.setattr(quorum_api, "candidate", lambda *a: Spy(factory(*a)))
    return calls


# ── ответы на «забираю» ──────────────────────────────────────────────────────
def test_take_replies(tmp_path: Path, taken_calls: list[tuple[str, tuple[Any, ...]]]) -> None:
    """Строки G01 и G02; машине ответ идёт только при решении той же эпохи."""
    five = ("a", "b", "a1", "a2", "a3", "a4")             # отказ одного из трёх решения не снимает
    rig = make(tmp_path, live=(1, 2, 3, 4), members=five).decide({4: "see"})
    t = rig.data().taking
    assert t is not None and t.nodes == ("a1", "a2", "a3")
    n = t.n
    assert rig.side.gw_word(1, QTakeOk("a", 9, n)) is True                # под другую эпоху: моё, но петля
    assert rig.rules().count("G01") == 0 and taken_calls == []
    assert rig.side.gw_word(1, QTakeOk("a", 4, n)) is True
    assert rig.rules().count("G01") == 1 and taken_calls == [("take_ok", ("a1", n))]
    assert rig.side.gw_word(1, QTakeOk("a", 4, n)) is True                # повтор — петля
    assert rig.rules().count("G01") == 1
    assert rig.side.gw_word(4, QTakeOk("a", 4, n)) is True                # узел вне решения — петля
    assert rig.rules().count("G01") == 1
    now = rig.data().taking
    assert now is not None and now.ok == ("a1",)
    assert rig.side.gw_word(1, QTakeNo("a", 4, n, "seen")) is True
    left = rig.data().taking
    assert rig.rules()[-1] == "G02" and left is not None and left.ok == () and "a1" in left.nodes
    assert taken_calls[-1] == ("take_no", ("a1", n))
    assert rig.side.gw_word(2, QTakeNo("a", 4, n, "lapsed")) is True      # отказ не подтверждавшего: строке петля,
    assert rig.rules().count("G02") == 1 and taken_calls[-1] == ("take_no", ("a2", n))   # а машине он нужен
    assert rig.backs == []


@pytest.mark.parametrize("word", [QTakeOk("b", 4, 1), QTakeNo("b", 4, 1, "seen")])
def test_reply_about_the_other_line_is_not_mine(tmp_path: Path, word: Any) -> None:
    rig = make(tmp_path, data=taken())
    assert rig.side.gw_word(1, word) is False and rig.sent == []
    assert rig.side.gw_word(99, QTakeOk("a", 4, 1)) is False              # слот не по форме


def test_reply_without_a_pair_is_not_mine(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.mine = None
    assert rig.side.gw_word(1, QTakeOk("a", 4, 1)) is False
    assert rig.side.gw_word(1, qview("uns")) is False and rig.machine.hold.heard() == ()


# ── взгляды шлюзов ───────────────────────────────────────────────────────────
def test_view_words(tmp_path: Path) -> None:
    """Моё — `qview` своей линии о клоне; помнится и без машины."""
    rig = make(tmp_path)
    rig.away = False
    assert rig.side.gw_word(1, qview("uns", t="h")) is False
    assert rig.side.gw_word(1, qview("uns", l="b")) is False
    assert rig.machine.hold.heard() == () and not rig.machine.hold.exists()
    assert rig.side.gw_word(1, qview("uns")) is True and rig.machine.hold.heard() == (1,)
    assert rig.gw("qask") == []                           # машины нет — опрашивать некому
    rig.away = True
    rig.voter.view = "see"
    rig.side.due()
    assert [s for s, _ in rig.gw("qask")] == [1, 2]       # помнимое «не вижу» открыло эпизод новой машине


def test_word_of_a_gateway_outside_the_members_lives_till_it_enters(tmp_path: Path) -> None:
    """Живость канала спрашивают и у слота вне состава, чьё слово помнится: шлюз повторит взгляд только по смене."""
    rig = make(tmp_path, live=(1, 2, 3))
    rig.voter.view = "see"
    assert rig.side.gw_word(3, qview("uns")) is True
    rig.run(3, says={1: "see", 2: "see"})
    assert 3 in rig.machine.hold.heard() and rig.gw("qask") == []
    rig.said = rig.quo(members=WIDE)
    rig.side.due()
    assert [s for s, _ in rig.gw("qask")] == [1, 2, 3]    # помнимое «не вижу» вошедшего узла открыло эпизод
    rig.live.discard(3)
    rig.side.due()
    assert 3 not in rig.machine.hold.heard()                   # канал закрылся — слово забыто


def test_view_without_a_round_asks_at_once(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.voter.view = "see"
    rig.side.due()
    assert rig.gw("qask") == []
    assert rig.side.gw_word(2, qview("uns")) is True
    assert [s for s, _ in rig.gw("qask")] == [1, 2]


def test_routes_pass_the_clone_view_after_the_leader(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Слово `qview{t: r}` лидер запоминает и отдаёт дальше — стороне; строки о неразобранном слове нет."""
    caplog.set_level("DEBUG", logger=LOGGER)
    rig = make(tmp_path, data=taken())
    stored: list[tuple[int, QView]] = []

    def lead_view(slot: int, v: QView) -> bool:
        stored.append((slot, v))
        return v.t == "h"

    routes = Routes()
    routes.on_gw(QView, lead_view)
    qback_routes(routes, rig.side)
    assert routes.gw(1, qview("uns")) is True and routes.gw(2, qview("see", t="h")) is True
    assert routes.gw(1, QTakeOk("a", 4, 7)) is True and routes.gw(1, QTakeNo("a", 4, 7, "seen")) is True
    assert len(stored) == 2 and rig.machine.hold.heard() == (1,) and rig.rules() == ["G01", "G02"]
    assert "gwword_unrouted" not in codes(caplog)
    assert routes.gw(1, QTakeOk("b", 4, 7)) is False and codes(caplog).count("gwword_unrouted") == 1


# ── ничья ────────────────────────────────────────────────────────────────────
def test_tie_is_told_once_per_episode(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Строка журнала раз на эпизод; автомату ничья не идёт."""
    caplog.set_level("DEBUG", logger=LOGGER)
    rig = make(tmp_path, live=(1, 2, 3), members=WIDE)
    even = {2: "see", 3: "see"}                           # свой и первый шлюз «нет», двое видят
    assert rig.run(T.tie_s + 15, says=even, until=lambda: LOG_TIE in codes(caplog))
    rig.run(30, says=even)
    assert codes(caplog).count(LOG_TIE) == 1
    rig.side.gw_word(1, qview("see"))                     # ничьей нет дольше срока отбоя
    rig.run(T.tie_clear_s + 15, says={1: "see", 2: "see", 3: "see"})
    assert codes(caplog).count(LOG_TIE) == 1
    rig.side.gw_word(1, qview("uns"))
    assert rig.run(T.tie_s + 15, says=even, until=lambda: codes(caplog).count(LOG_TIE) == 2)
    assert rig.steps(Tie) == [] and all(ev.kind != TB or ev.body.step is None for ev in rig.sent)
    assert rig.rules() == []


# ── замки и швы ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("seam", ["gw.say", "gw.alive", "line.st_part", "line.proposed", "line.away",
                                  "voter.raise", "voter.epoch_in"])
def test_holder_reads_are_free_inside_the_seams(tmp_path: Path, seam: str) -> None:
    """Под замком держателя швы не зовутся — чтения держателя из другого потока не ждут."""
    rig = make(tmp_path)
    rig.jrn_e = 5
    seen: list[Any] = []

    def inside() -> None:
        got: list[Any] = []

        def other() -> None:
            got.append((rig.machine.hold.exists(), rig.side.seen(), rig.machine.hold.heard()))
        th = threading.Thread(target=other, daemon=True)
        th.start()
        th.join(2)
        assert got, f"чтение держателя ждёт замка внутри {seam}"
        seen.append(got[0])

    rig.hooks[seam] = inside
    rig.decide()
    assert seen


def test_unpaired_does_not_take_the_order_lock(tmp_path: Path) -> None:
    """Удаление пары приходит посреди входа стороны и не ждёт его."""
    rig = make(tmp_path)
    done: list[int] = []

    def inside() -> None:
        th = threading.Thread(target=lambda: (rig.side.unpaired(), done.append(1)), daemon=True)
        th.start()
        th.join(2)
        rig.hooks.clear()

    rig.hooks["gw.say"] = inside
    rig.side.due()
    assert done == [1]


def test_seams_are_called_outside_transactions(tmp_path: Path) -> None:
    """Стенд сверяет каждый вызов шва; здесь — что сверка стенда ловит вызов из транзакции."""
    rig: Rig = make(tmp_path)
    with rig.kernel.tx(immediate=True):
        with pytest.raises(AssertionError):
            rig.seam("probe")
    rig.opened()                                          # весь путь прошёл под той же сверкой
    rig.home(epoch=5)
    rig.side.tick()
    assert rig.rules()[-1] == "B02"


# ── читатель фактов ──────────────────────────────────────────────────────────
def test_reader_core_and_facts(tmp_path: Path) -> None:
    rig = make(tmp_path, data=taken())
    rig.jrn_e, rig.back = 6, "merging"
    with rig.kernel.tx() as cur:
        core, facts = rig.reader.core(cur), rig.reader.facts(cur)
    assert isinstance(core, QBackCore)
    assert (core.d, core.paired, core.side, core.out.state, core.back.state, core.jrn_e) == (
        taken(), True, "a", "away", "merging", 6)
    assert facts == QBackFacts(paired=True, side="a", out="away", back="merging", own_e=4, exists=False)
    rig.side.due()
    rig.voter.there = False
    with rig.kernel.tx() as cur:
        assert rig.reader.facts(cur) == QBackFacts(paired=True, side="a", out="away", back="merging", own_e=None,
                                                   exists=True)
    rig.mine = None
    rig.asked.clear()
    with rig.kernel.tx() as cur:
        core, facts = rig.reader.core(cur), rig.reader.facts(cur)
    assert (core.paired, core.side, facts.paired, facts.side, facts.own_e) == (False, None, False, None, None)
    assert rig.asked == [] and isinstance(core.d, QBackData)             # линии нет — голосующего не спрашивают
