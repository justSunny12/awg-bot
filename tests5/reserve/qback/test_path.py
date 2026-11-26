"""Сторона кандидата своей линии: весь путь решения «забираю своих», порядок «диск → подъём → слово», эпоха в
опросе, эпоха своего голосующего."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.quorum.model import Confirm
from awgbot.agent.reserve.move.table_model import QuorumBack
from awgbot.agent.reserve.quorum.qback_model import QBackData
from awgbot.agent.reserve.quorum.qback_turn import LOG_DISK
from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.quorum.words import QAsk, QTake, QTakeOk
from tests5.reserve.qback._make import taken
from tests5.reserve.qback._side import LOGGER, T, WIDE, Rig, codes, make

SEES = {3: "see"}                                        # третий шлюз клон видит


def wide(tmp_path: Path, state: str = "away") -> Rig:
    return make(tmp_path, live=(1, 2, 3), members=WIDE, state=state)


def test_whole_path_from_away_to_home(tmp_path: Path) -> None:
    """Строки B01, B06, G01, B06t, B02."""
    rig = wide(tmp_path, "off")
    rig.side.tick()
    assert rig.state() == "away" and rig.rules() == ["B01"]
    rig.decide(SEES)
    t = rig.data().taking
    assert t is not None and (t.e, t.nodes, t.stage) == (4, ("a1", "a2"), "confirm")
    takes = rig.gw("qtake")
    assert [s for s, _ in takes] == [1, 2]                # ровно узлам шага: видящему шлюзу слова нет
    assert all(w == QTake(l="a", e=4, n=t.n, how="vote") for _, w in takes)
    assert rig.voter.epoch == 5 and rig.voter.fact == 4   # эпоха слова — решения, не поднятая
    assert rig.side.gw_word(1, QTakeOk("a", 4, t.n)) is True
    assert rig.rules()[-1] == "G01" and rig.backs == []   # своего голоса и одного шлюза на большинство мало
    assert rig.side.gw_word(2, QTakeOk("a", 4, t.n)) is True
    assert rig.rules()[-2:] == ["G01", "B06t"] and rig.backs == [QuorumBack(y=1, v=4)]
    assert rig.log.index(("back", QuorumBack(y=1, v=4))) > rig.at("raise", 5)
    opened = rig.data().taking
    assert opened is not None and (opened.stage, opened.ok) == ("opened", ("a1", "a2"))
    rig.home(epoch=5)
    rig.side.tick()
    assert rig.rules()[-1] == "B02" and rig.data() == QBackData() and rig.state() == "off"
    rig.pump()
    assert rig.gw("qrel") == [] and rig.waiting() == 0    # эпоха e + 1 у шлюзов стала фактом
    assert rig.voter.epoch == 5 == rig.voter.fact and rig.side.seen() is None


def test_back_gets_the_event_in_the_same_transaction(tmp_path: Path) -> None:
    """Строка B06t: событие возврату и стадия `opened` — одной фиксацией."""
    rig = wide(tmp_path).decide(SEES)
    rig.back_fail = True
    rig.confirm(only=(1,))
    with pytest.raises(RuntimeError):
        rig.side.gw_word(2, QTakeOk("a", 4, rig.gw("qtake")[0][1].n))
    t = rig.data().taking
    assert t is not None and (t.stage, t.ok) == ("confirm", ("a1", "a2"))
    assert "B06t" not in rig.rules() and rig.backs == []


def test_qtake_does_not_outrun_the_disk(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """«Забираю» не обгоняет диск: запись на диске раньше подъёма, подъём раньше первого слова."""
    caplog.set_level("DEBUG", logger=LOGGER)
    rig = make(tmp_path).decide()
    disk = next(i for i, x in enumerate(rig.log) if x[0] == "disk" and x[1][-1:] == ("B06",))
    written = rig.log[disk][2]
    assert written.taking is not None and written.taking.stage == "confirm" and written.took is not None
    up = rig.at("raise", 5)
    first = next(i for i, x in enumerate(rig.log) if x[0] == "gw" and isinstance(x[2], QTake))
    assert disk < up < first and rig.log[first][4] == 5   # к слову голосующий уже поднят
    assert [x for x in rig.log[:disk] if x[0] in ("raise", "rollback")] == []
    assert LOG_DISK not in codes(caplog)


def test_disk_failure_holds_the_raise_and_the_words(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Диск отказал — ни подъёма, ни слова; следующий оборот пробует снова."""
    caplog.set_level("DEBUG", logger=LOGGER)
    rig = make(tmp_path)
    rig.disk_fail = True
    assert rig.run(T.hold_s + 5, until=lambda: "B06" in rig.rules())
    assert rig.data().taking is not None
    assert not rig.has("raise") and not rig.has("disk") and rig.gw("qtake") == []
    assert codes(caplog).count(LOG_DISK) == 1
    rig.disk_fail = False
    assert rig.run(T.confirm_s, until=lambda: bool(rig.gw("qtake")))
    first = next(i for i, x in enumerate(rig.log) if x[0] == "gw" and isinstance(x[2], QTake))
    assert rig.at("disk") < rig.at("raise", 5) < first
    assert rig.rules()[-1] == "B06r"


def test_ask_never_names_the_raised_epoch(tmp_path: Path) -> None:
    """Опрос не называет поднятую эпоху: при решении — его эпоха, после снятия — эпоха факта."""
    rig = make(tmp_path).decide()
    assert rig.voter.epoch == 5 and rig.voter.fact == 4
    before = len(rig.gw("qask"))
    rig.run(5)
    later = rig.gw("qask")[before:]
    assert later and all(w.e == 4 for _, w in later)
    # решение снято — голосующий откатан раньше следующего опроса
    assert rig.run(T.confirm_s + 6, until=lambda: "B12" in rig.rules())
    rig.run(6)
    tail = rig.log[rig.at("rollback"):]
    stop = next((i for i, x in enumerate(tail) if x[0] == "raise"), len(tail))
    after = [x for x in tail[:stop] if x[0] == "gw" and isinstance(x[2], QAsk)]
    assert after and all(x[4] == 4 for x in after)
    assert all(w.e == 4 for _, w in rig.gw("qask"))       # e + 1 решения не названа ни разу


def test_ask_epoch_is_the_decision_or_the_voter_read_anew(tmp_path: Path) -> None:
    """`g` — поколение действующего состава; `e` — решения, иначе своего голосующего, иначе 0."""
    rig = make(tmp_path / "voter")
    rig.said = rig.quo(g=3)
    rig.voter.epoch = rig.voter.fact = rig.jrn_e = 9
    rig.side.due()
    asks = rig.gw("qask")
    assert [s for s, _ in asks] == [1, 2] and all(w == QAsk(l="a", g=3, e=9, n=asks[0][1].n) for _, w in asks)
    assert rig.sent == []                                 # опрос — слово, не событие автомату
    rig = make(tmp_path / "taking", data=taken("opened", e=3))
    rig.back = "merging"
    rig.voter.epoch = rig.voter.fact = 9
    rig.side.due()
    assert [w.e for _, w in rig.gw("qask")] == [3, 3]
    rig = make(tmp_path / "none")
    rig.voter.there = False
    rig.side.due()
    assert [w.e for _, w in rig.gw("qask")] == [0, 0]


def test_voter_is_kept_not_below_the_journal_epoch(tmp_path: Path) -> None:
    """Известная эпоха своей линии — эпоха своего журнала."""
    rig = make(tmp_path)
    rig.jrn_e = 7
    rig.side.due()
    assert rig.has("epoch_in", 7) and rig.voter.epoch == 7 == rig.voter.fact
    count = len([x for x in rig.log if x[0] == "epoch_in"])
    rig.run(3)
    assert len([x for x in rig.log if x[0] == "epoch_in"]) == count      # сравнялась — больше не трогается
    assert rig.asked and set(rig.asked) == {"awgqar"}     # голосующий — интерфейса зонда к клону


def test_no_voter_no_decision(tmp_path: Path) -> None:
    """Строка B06: голосующего нет — взгляд `new`, решения нет."""
    rig = make(tmp_path)
    rig.voter.there = False
    rig.run(T.hold_s + 10)
    assert rig.steps(Confirm) and rig.rules() == [] and rig.gw("qtake") == []
    assert rig.side.seen() == Seen(y=0, v=3)              # шлюзы «нет», свой — без взгляда
    assert all(w.e == 0 for _, w in rig.gw("qask"))


def test_single_voter_counts_but_never_decides(tmp_path: Path) -> None:
    """Шлюзов в составе нет — счёт есть, шага подтверждения нет."""
    rig = make(tmp_path, live=(), members=("a", "b"))
    rig.run(T.hold_s + 20)
    assert rig.machine.exists() and rig.side.seen() == Seen(y=0, v=1)
    assert rig.steps(Confirm) == [] and rig.rules() == [] and rig.gw("qask") == []
    rig.voter.view = "see"
    rig.side.due()
    assert rig.side.seen() == Seen(y=1, v=1)
