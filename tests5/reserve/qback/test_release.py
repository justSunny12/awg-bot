"""Сторона кандидата своей линии: снятие решения — перезапуск, срыв возврата, шаг `Rel`, возврат другим путём,
удаление пары; такт стороны."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.quorum.model import Confirm, Rel
from awgbot.agent.reserve.quorum.qback_model import QBACK_RETRY_S, QBackData
from awgbot.agent.reserve.quorum.qback_side import LOG_STEP
from awgbot.agent.reserve.quorum.qback_table import TB, TQ
from awgbot.agent.wire.quorum.words import QRel
from tests5.reserve.qback._make import body, taken
from tests5.reserve.qback._side import LOGGER, T, WIDE, Rig, codes, make

REL = QRel(l="a", e=4)


def test_restart_in_confirm_releases(tmp_path: Path) -> None:
    """Строка B12r: в строке решение ждёт подтверждений, а в новой машине его нет."""
    rig = make(tmp_path).decide()
    mark = len(rig.log)
    rig.restart().side.tick()
    assert "B12r" in rig.rules() and rig.data() == QBackData()
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]
    assert not rig.has("raise", since=mark) and rig.voter.epoch == 4     # голосующий не поднят
    assert rig.gw("qtake", mark) == []


def test_restart_in_opened_keeps_the_decision_while_back_runs(tmp_path: Path) -> None:
    """Строка B02: возврат идёт — решение цело, голосующий поднят снова, слов нет."""
    rig = make(tmp_path).opened()
    kept = rig.data()
    assert rig.back == "asking"
    mark = len(rig.log)
    rig.restart()
    for _ in range(3):
        rig.shift(1)
        rig.side.tick()
        rig.pump()
    assert rig.data() == kept and rig.has("raise", 5, since=mark) and rig.voter.epoch == 5
    assert rig.gw("qrel") == [] and rig.gw("qtake", mark) == []
    assert not rig.has("rollback", since=mark)
    rig.home(epoch=5)
    rig.side.tick()
    rig.pump()
    assert rig.rules()[-1] == "B02" and rig.data() == QBackData() and rig.gw("qrel") == []
    assert rig.voter.epoch == 5 == rig.voter.fact


def test_back_did_not_take_the_event(tmp_path: Path) -> None:
    """Строка B13: возврат не пошёл — `qrel`, отметка срыва; новое решение — не раньше срока."""
    rig = make(tmp_path)
    rig.back_takes = False
    rig.decide().confirm()
    assert rig.rules()[-1] == "B06t" and rig.backs == [] and rig.back == "idle"
    rig.side.tick()
    assert "B13" in rig.rules()
    d = rig.data()
    assert d.taking is None and d.took is None and d.failed_at == rig.clock.moment()
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]
    assert rig.has("rollback") and rig.voter.epoch == 4
    tried = len(rig.steps(Confirm))
    rig.run(QBACK_RETRY_S - 5)
    assert rig.rules().count("B06") == 1 and len(rig.steps(Confirm)) > tried     # шаг строки не находит
    assert not rig.machine.confirming()                   # машина сброшена сверкой
    assert rig.run(15, until=lambda: rig.rules().count("B06") == 2)


def test_return_broke_while_still_away(tmp_path: Path) -> None:
    """Строка B13: возврат начался и сорвался — решение снято, голосующий откатан сверкой."""
    rig = make(tmp_path).opened()
    rig.side.tick()
    assert rig.data().taking is not None and "B13" not in rig.rules()    # возврат идёт: решение держится
    rig.back = "idle"
    mark = len(rig.log)
    rig.side.tick()
    assert "B13" in rig.rules() and rig.data().failed_at == rig.clock.moment()
    assert rig.has("rollback", since=mark) and rig.voter.epoch == 4
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]


def test_rel_step_releases_in_confirm(tmp_path: Path) -> None:
    """Строка B12 через настоящую машину: срок подтверждения вышел."""
    rig = make(tmp_path).decide()
    assert rig.run(T.confirm_s + 6, until=lambda: "B12" in rig.rules())
    assert rig.steps(Rel) and rig.data().taking is None
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)] and rig.waiting() == 0


def test_rel_goes_to_took_and_step_nodes_through_the_engine(tmp_path: Path) -> None:
    """По возрастанию имени узла, сервер пропущен; шлюз без канала очередь не держит."""
    rig = make(tmp_path, data=taken(nodes=("a2", "a1")), live=(1, 3))
    assert rig.send(TB, body(Rel(("a3", "b")))) == "B12"
    rig.pump()
    said = [(x[1], x[2], x[3]) for x in rig.log if x[0] == "gw"]
    assert said == [(1, REL, True), (2, REL, False), (3, REL, True)] and rig.waiting() == 0


def test_rel_step_is_a_loop_while_the_return_runs(tmp_path: Path) -> None:
    """Возврат идёт — решение не снимают ни шаг машины, ни сверка, ни «машины нет»."""
    rig = make(tmp_path, data=taken("opened"))
    rig.back = "merging"
    before = rig.data()
    assert rig.send(TB, body(Rel(("a1",)))) == "" and rig.send(TB, body(None)) == ""
    rig.away = False                                      # и «машины нет» решения не снимает
    rig.side.tick()
    assert rig.data() == before and rig.rules() == []
    rig.pump()
    assert rig.gw("qrel") == []


@pytest.mark.parametrize("state, rule", [("away", "B02"), ("off", "B04")])
def test_button_return_in_the_middle_of_confirm(tmp_path: Path, state: str, rule: str) -> None:
    """Строка B02 (и B04, пока шаг такта состояние ещё не перевёл): вернулись другим путём — `qrel`."""
    rig = make(tmp_path, state=state)
    rig.decide()
    rig.home()
    rig.side.tick()
    assert rig.rules()[-1] == rule
    assert rig.data() == QBackData() and not rig.machine.exists()
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]
    assert rig.has("rollback") and rig.voter.epoch == 4


def test_quorum_switched_off_in_confirm(tmp_path: Path) -> None:
    """Строка B04: решение ждёт подтверждений, а машины больше нет."""
    rig = make(tmp_path).decide()
    rig.said = rig.quo(active=False)
    rig.side.tick()
    assert rig.rules()[-1] == "B04" and rig.data() == QBackData() and rig.state() == "away"
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]


def test_unpair_with_obligations(tmp_path: Path) -> None:
    """Строка B50; `unpaired()` — память стороны пуста."""
    rig = make(tmp_path).decide()
    assert rig.machine.heard() == (1, 2)
    assert rig.send("unpair") == "B50"
    assert rig.data() == QBackData() and rig.state() == "off"
    rig.pump()
    assert rig.gw("qrel") == [(1, REL), (2, REL)]         # смена состояния поставленных слов не сняла
    rig.mine = None
    mark = len(rig.log)
    rig.side.unpaired()
    assert not rig.machine.exists() and rig.machine.heard() == () and rig.side.seen() is None
    assert rig.side.wait_s() is None
    rig.side.tick()
    rig.mine = "a"                                        # пара заведена заново: прежняя отметка «поднимал» забыта
    rig.side.tick()
    assert not rig.has("rollback", since=mark) and not rig.has("raise", since=mark)


def test_tick_goes_on_after_a_failed_refresh(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Такт: сбой шага такта — строка журнала, сверка после него идёт."""
    caplog.set_level("DEBUG", logger=LOGGER)
    rig = make(tmp_path, state="off")
    rig.fail = lambda ev: ev.kind == TQ
    rig.side.tick()
    assert codes(caplog).count(LOG_STEP) == 1 and rig.rules() == [] and rig.machine.exists()
    rig.fail = None
    rig.side.tick()
    assert rig.rules() == ["B01"] and codes(caplog).count(LOG_STEP) == 1


def test_failed_machine_event_goes_to_the_caller_after_the_refresh(tmp_path: Path) -> None:
    """Оборот: событие шага не прошло — исключение вызывающему, шаг такта и сверка всё равно идут."""
    rig = make(tmp_path, live=(1, 2, 3), members=WIDE, state="off")
    rig.fail = lambda ev: ev.kind == TB
    with pytest.raises(RuntimeError):
        rig.side.tick()
    assert rig.rules() == ["B01"]
    rig.fail = lambda ev: ev.kind == TB and isinstance(getattr(ev.body, "step", None), Confirm)
    with pytest.raises(RuntimeError):
        rig.run(T.hold_s + 5, says={3: "see"})
    assert rig.data().taking is None and not rig.machine.confirming()    # сверка привела машину к строке
    assert rig.gw("qtake") == [] and not rig.has("raise")


def test_wait_follows_the_machine_term(tmp_path: Path) -> None:
    rig: Rig = make(tmp_path)
    assert rig.side.wait_s() is None                      # машины ещё нет
    rig.side.due()
    w = rig.side.wait_s()
    assert w is not None and 0 < w <= T.ask_slow_s * 2
    rig.away = False
    rig.side.due()
    assert rig.side.wait_s() is None
