"""Откат аплинка, отложенный службой хоста: пока он не исполнен, на диске стоит новый конфиг, а вопрос хранит
отпечаток прежнего. Такт сначала откатывает и только потом сравнивает стоящее с вопросами; пока откат отложен,
вопрос «не знает», правили ли аплинк руками, — он висит, виден человеку и отвечается.

Цена ошибки: вопрос снимается как «правка руками» до отката, человеку сказана неправда, а сервер, ждущий ответа,
документ не повторит — вопрос не вернётся, пока документ не сменится по другому поводу.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Recovered, UplinkPut
from awgbot.agent.wire.gwchan import prints
from awgbot.proto.errors import ApiError

from ._make import MOVED_UPLINK, document

UP = prints.uplink_print(MOVED_UPLINK)


def _disk(rig):
    """Сцена: не вставшая транзакция оставляет новый конфиг стоящим; откат службы хоста (`roll` — исход; `None` —
    журнал не доведён) возвращает прежний, если исход `ok`; журнал отката стоит, пока откат отложен."""
    s, box = rig.scene, {"roll": None, "prev": None}
    real = s._uplink_put

    def put(up, fresh=False, wait=20):
        box["prev"] = s.up
        got = real(up, fresh, wait)
        if got.state in ("revert_pending", "revert_failed"):
            s.up = up
        s.txn_open = got.state == "revert_pending"
        return got
    s.gwhost.reset("uplink_put")
    s._on(s.gwhost, "gwhost", "uplink_put", put)

    def recover():
        got = box["roll"]
        if got is not None:
            box["roll"], s.txn_open = None, False
            if got.ok:
                s.up = box["prev"]
        return got
    s.gwhost.reset("uplink_recover")
    s._on(s.gwhost, "gwhost", "uplink_recover", recover)
    return box


def _deferred(rig):
    box = _disk(rig)
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.up_put = UplinkPut(state="revert_pending", why="no_handshake")
    with pytest.raises(ApiError):
        rig.answer("uplink", UP, True)
    return box


def _asked(rig):
    return [q.section for q in rig.asker().pending()]


def _answers(rig):
    rig.scene.up_put = UplinkPut(state="applied")
    assert rig.answer("uplink", UP, True).accepted is True
    assert rig.scene.acks()[-1].applied == ("uplink",)


def test_the_tick_rolls_back_before_it_compares(rig):
    box = _deferred(rig)
    box["roll"] = Recovered(ok=True, interrupted=False)
    rig.tick()
    assert ("uplink", "hand") not in rig.scene.closed(), "вопрос снят как правка руками до отката"
    assert _asked(rig) == ["uplink"]
    _answers(rig)


def test_an_interrupted_transaction_is_rolled_back_before_questions_are_compared(rig):
    """Агент перезапустился посреди «Применить»: отметки нет, новый конфиг стоит, журнал откатит такт."""
    box = _disk(rig)
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    box["prev"], rig.scene.up, rig.scene.txn_open = rig.scene.up, MOVED_UPLINK, True
    box["roll"] = Recovered(ok=True, interrupted=True)
    rig.tick()
    assert ("uplink", "hand") not in rig.scene.closed(), "вопрос снят как правка руками до отката"
    assert _asked(rig) == ["uplink"]


def test_a_second_answer_before_the_tick_is_not_stale(rig):
    _deferred(rig)
    assert _asked(rig) == ["uplink"], "вопрос скрыт, пока откат отложен"
    with pytest.raises(ApiError) as e:
        rig.answer("uplink", UP, True)
    assert e.value.data.get("why") == "uplink_revert_pending", e.value.data
    assert ("uplink", "hand") not in rig.scene.closed()


@pytest.mark.parametrize("busy", ["none", "refused"])
def test_a_long_deferred_revert_keeps_the_question(rig, busy):
    _deferred(rig)
    if busy == "refused":
        rig.scene.fail["gwhost.uplink_recover"] = ApiError("unavailable", {})
    rig.tick()
    rig.tick()
    assert ("uplink", "hand") not in rig.scene.closed() and _asked(rig) == ["uplink"]
    rig.scene.fail.pop("gwhost.uplink_recover", None)
    _answers(rig)


def test_a_failed_rollback_asks_again_about_what_stands(rig):
    box = _deferred(rig)
    box["roll"] = Recovered(ok=False, interrupted=False)
    rig.tick()
    rig.tick()                                          # откат прошёл — отметки нет, сравнение идёт с тем, что стоит
    assert ("uplink", "hand") not in rig.scene.closed() and _asked(rig) == ["uplink"]
    _answers(rig)


def test_a_repeated_document_while_the_revert_waits_compares_nothing(rig):
    """Сервер повторил документ, а откат всё ещё не исполнен (замки заняты): стоящий новый конфиг совпал бы с
    присланным — «применено», хотя откат вот-вот вернёт прежний."""
    box = _deferred(rig)
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK))
    assert ack is not None and "uplink" not in ack.applied and ack.wait.get("uplink") == UP, ack
    assert ("uplink", "server") not in rig.scene.closed() and _asked(rig) == ["uplink"]
    box["roll"] = Recovered(ok=True, interrupted=False)
    rig.tick()
    assert ("uplink", "hand") not in rig.scene.closed() and _asked(rig) == ["uplink"]
    _answers(rig)
    assert rig.scene.acks()[-1].gen == 6


@pytest.mark.parametrize("state", ["revert_pending", "revert_failed"])
def test_the_silent_path_keeps_its_question_too(rig, state):
    """Первый аплинк шлюза не встал без возврата прежнего: вопрос не снимается сравнением с прежним."""
    s = rig.scene
    box = _disk(rig)
    s.up, s.fresh, s.up_put = None, True, UplinkPut(state=state, why="no_handshake")   # type: ignore[arg-type]
    rig.send(document(uplink=MOVED_UPLINK))
    assert s.up == MOVED_UPLINK
    rig.tick()
    assert ("uplink", "hand") not in s.closed() and _asked(rig) == ["uplink"]
    box["roll"] = Recovered(ok=True, interrupted=False) if state == "revert_pending" else None
    rig.tick()
    rig.tick()
    assert ("uplink", "hand") not in s.closed() and _asked(rig) == ["uplink"]
