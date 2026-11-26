"""Сторона кандидата: край оборота — событие шага «подтверждений хватило» автомату не прошло."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.quorum.model import Take
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.wire.quorum.words import QTakeOk
from tests5.reserve.qcand._make import TC
from tests5.reserve.qcand._side import T, make


def _take(ev: Event) -> bool:
    return ev.kind == TC and isinstance(getattr(ev.body, "step", None), Take)


def test_lost_take_event_does_not_hang_the_decision(tmp_path: Path) -> None:
    """Второй раз машина шаг не выдаст: сверка снимает её решение, следующий круг подтверждает решение строки
    заново — стадия подтверждения пройдена."""
    rig = make(tmp_path).decide()
    t = rig.data().taking
    assert t is not None
    rig.fail = _take
    with pytest.raises(RuntimeError):
        rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    now = rig.data().taking
    assert now is not None and now.stage == "confirm" and "T06t" not in rig.rules()
    assert not rig.machine.hold.decided() and not rig.machine.hold.confirming()
    rig.fail = None
    sent = len(rig.gw("qtake"))
    assert rig.run(T.confirm_s, until=lambda: len(rig.gw("qtake")) > sent)
    assert rig.rules()[-1] == "T06r"
    slot, word = rig.gw("qtake")[-1]
    assert word.e == t.e and rig.side.guest_word(slot, QTakeOk(l="a", e=word.e, n=word.n))
    assert rig.rules()[-1] == "T06t" and rig.machine.hold.decided()


def test_lost_take_event_is_released_by_the_tick(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    t = rig.data().taking
    assert t is not None
    rig.fail = _take
    with pytest.raises(RuntimeError):
        rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    rig.fail = None
    rig.side.tick()
    assert "T12r" in rig.rules() and rig.data().taking is None and rig.data().took is None
