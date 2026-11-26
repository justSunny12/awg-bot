"""Сторона кандидата своей линии: края — несостоявшееся событие шага машины, ждущие `qrel` под следующими
переходами, шаги машины при идущем возврате, круги подтверждения, каналы предложенного состава, срок."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.quorum.model import Confirm
from awgbot.agent.reserve.move.table_model import QuorumBack
from awgbot.agent.reserve.quorum.cand_moves import secs
from awgbot.agent.reserve.quorum.qback_model import QBackData
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QRel, QTakeOk
from tests5.reserve.qback._side import T, WIDE, Rig, make

REL = QRel(l="a", e=4)
SEES = {3: "see"}                                        # третий шлюз клон видит


def wide(tmp_path: Path) -> Rig:
    return make(tmp_path, live=(1, 2, 3), members=WIDE)


def test_lost_take_event_does_not_hang_the_decision(tmp_path: Path) -> None:
    """Событие «подтверждений хватило» автомату не прошло, а второй раз машина его не выдаст: сверка снимает решение
    машины, следующий круг подтверждает то же решение строки заново — возврат начинается."""
    rig = wide(tmp_path).decide(SEES)
    rig.back_fail = True
    rig.confirm(only=(1,))
    with pytest.raises(RuntimeError):
        rig.side.gw_word(2, QTakeOk("a", 4, rig.gw("qtake")[0][1].n))
    t = rig.data().taking
    assert t is not None and t.stage == "confirm" and rig.backs == []
    assert not rig.machine.hold.decided() and not rig.machine.hold.confirming()
    rig.back_fail = False
    sent = len(rig.gw("qtake"))
    assert rig.run(T.confirm_s, says=SEES, until=lambda: len(rig.gw("qtake")) > sent)
    assert rig.rules()[-1] == "B06r" and all(w.e == 4 for _, w in rig.gw("qtake"))
    rig.confirm()
    assert rig.rules()[-1] == "B06t" and rig.backs == [QuorumBack(y=1, v=4)]
    rig.pump()
    assert rig.gw("qrel") == []


def test_lost_take_event_is_released_by_the_tick(tmp_path: Path) -> None:
    """То же, но раньше нового круга пришёл такт: сверка без шага снимает решение строки со словами `qrel`."""
    rig = wide(tmp_path).decide(SEES)
    rig.back_fail = True
    rig.confirm(only=(1,))
    with pytest.raises(RuntimeError):
        rig.side.gw_word(2, QTakeOk("a", 4, rig.gw("qtake")[0][1].n))
    rig.side.tick()
    assert rig.rules()[-1] == "B12r" and rig.data() == QBackData()
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)] and rig.voter.epoch == 4


def test_waiting_qrel_outlives_the_next_transitions(tmp_path: Path) -> None:
    """Слова `qrel` снятого решения ещё ждут в очереди, а строка уже идёт дальше: конец отъезда и удаление пары их
    не снимают."""
    rig = make(tmp_path)
    rig.back_takes = False
    rig.decide().confirm()
    rig.side.tick()
    assert "B13" in rig.rules() and rig.waiting() == 2
    rig.home()
    rig.side.tick()
    assert rig.rules()[-1] == "B02" and rig.data() == QBackData() and rig.waiting() == 2
    assert rig.send("unpair") == "B50" and rig.waiting() == 2
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]


def test_unpair_keeps_the_waiting_qrel_of_an_earlier_release(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.back_takes = False
    rig.decide().confirm()
    rig.side.tick()
    assert rig.data().failed_at is not None and rig.waiting() == 2
    assert rig.send("unpair") == "B50" and rig.data() == QBackData() and rig.waiting() == 2
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]


def test_machine_confirm_while_the_return_runs_says_nothing(tmp_path: Path) -> None:
    """Процесс перезапущен при идущем возврате: новая машина доходит до подтверждения, а решение в строке его не
    ждёт — ни диска, ни «забираю», решение машины снято."""
    rig = make(tmp_path).opened()
    assert rig.back == "asking"
    rig.restart()
    mark, was = len(rig.log), len(rig.steps(Confirm))
    assert rig.run(T.hold_s + 10, until=lambda: len(rig.steps(Confirm)) > was)
    t = rig.data().taking
    assert t is not None and t.stage == "opened" and not rig.machine.hold.confirming()
    assert rig.gw("qtake", mark) == [] and not rig.has("disk", since=mark)


def test_repeated_round_goes_only_to_the_nodes_still_awaited(tmp_path: Path) -> None:
    """Повтор круга: «забираю» — узлам шага (кто ещё не ответил), а не всем узлам решения."""
    rig = wide(tmp_path).decide(SEES)
    first = len(rig.gw("qtake"))
    rig.confirm(only=(1,))
    assert rig.run(T.confirm_s, says=SEES, until=lambda: len(rig.gw("qtake")) > first)
    assert rig.rules()[-1] == "B06r" and [s for s, _ in rig.gw("qtake")[first:]] == [2]


def test_decision_keeps_the_start_of_the_no_majority(tmp_path: Path) -> None:
    """В строку идёт начало большинства «нет» по машине, а не миг решения."""
    rig = make(tmp_path).decide()
    since = rig.data().no_since
    assert since is not None and secs(rig.clock.moment(), since) >= T.up_s


def test_gateway_of_the_proposed_members_is_asked_too(tmp_path: Path) -> None:
    """Канал шлюза, которого назвал только предложенный состав, сверка спрашивает наравне с действующими."""
    rig = make(tmp_path, live=(1, 2, 3))
    rig.proposed = MembersForm("a", 2, WIDE)
    rig.run(3)
    assert {s for s, _ in rig.gw("qask")} == {1, 2, 3}


def test_no_voter_is_not_a_no(tmp_path: Path) -> None:
    """Своего голосующего о клоне нет: взгляда нет — это не «не вижу»."""
    rig = make(tmp_path)
    rig.voter.there = False
    rig.run(T.hold_s + 5)
    tally = rig.machine.hold.tally(rig.clock.monotonic())
    assert tally is not None and "a" not in tally.no and set(tally.no) == {"a1", "a2"}


def test_wait_is_never_negative(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.due()
    rig.shift(600)
    assert rig.side.wait_s() == 0.0


def test_voter_is_raised_once_and_rolled_back_once(tmp_path: Path) -> None:
    """Отметка «поднимал»: пока решение исполняется, сверки голосующего больше не трогают; решение снято — откат
    один."""
    rig = make(tmp_path).opened()
    for _ in range(3):
        rig.shift(1)
        rig.side.tick()
    assert sum(1 for x in rig.log if x[:2] == ("raise", 5)) == 1
    rig.back = "idle"
    for _ in range(3):
        rig.shift(1)
        rig.side.tick()
    assert "B13" in rig.rules() and sum(1 for x in rig.log if x[0] == "rollback") == 1
