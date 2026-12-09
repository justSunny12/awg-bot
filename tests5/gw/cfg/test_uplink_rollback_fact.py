"""Откат аплинка впереди или уже исполнен — по факту службы хоста (журнал отката, `gw.host.uplink_pending()`), а не по
своей отметке: журнала нет — раздел документа и вопрос сравниваются со стоящим обычным путём.

Цена ошибки: отметка, пережившая журнал, навсегда выключает автоматические исходы раздела — аплинк, равный стоящему,
спрашивается вопросом, «оставить своё» спрашивается снова, вопрос правкой руками не снимается никогда; вопрос, не
перевешенный после неудачного отката, снимается как «правка руками».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.agent.gw.host.model import Recovered, UplinkPut
from awgbot.proto.errors import ApiError

from ._make import DEAD, MOVED_UPLINK, STANDING_UPLINK, document
from .test_uplink_deferred import UP, _asked, _deferred, _disk


def _flaky_standing(rig, when, n=1):
    """Чтение стоящего аплинка отказывает `n` раз — когда `when()`."""
    s, left = rig.scene, {"n": n}

    def conf():
        if left["n"] and when():
            left["n"] -= 1
            raise ApiError("unavailable", {})
        return s.up
    s.gwhost.reset("uplink_conf")
    s.gwhost.answer_with("uplink_conf", conf)


def _same_as_standing(rig, up):
    ack = rig.send(document(gen=6, uplink=up))
    assert ack is not None and "uplink" in ack.applied and "uplink" not in ack.wait, ack


def test_a_rollback_with_unread_standing_leaves_no_lasting_mark(rig):
    box = _deferred(rig)
    _flaky_standing(rig, lambda: True)
    box["roll"] = Recovered(ok=True, interrupted=False)
    rig.tick()                                          # откат исполнен, стоящее не прочиталось
    assert rig.scene.up == STANDING_UPLINK
    rig.tick()
    rig.tick()
    _same_as_standing(rig, STANDING_UPLINK)


def test_a_failed_revert_with_unread_standing_is_reread_by_the_tick(rig):
    s = rig.scene
    _disk(rig)
    _flaky_standing(rig, lambda: s.up == MOVED_UPLINK)
    s.up, s.fresh, s.up_put = None, True, UplinkPut(state="revert_failed", why="no_handshake")
    rig.send(document(uplink=MOVED_UPLINK))
    rig.tick()
    rig.tick()
    assert ("uplink", "hand") not in s.closed() and _asked(rig) == ["uplink"], "вопрос снят сравнением с прежним"
    _same_as_standing(rig, MOVED_UPLINK)


def test_a_reread_question_is_compared_again(rig):
    """Отпечаток, ждущий перечитывания, не сравнивается, пока не перечитан (чтение отказало и в откате такта), а
    перечитанный — сравнивается: правку руками после этого такт видит."""
    s = rig.scene
    _disk(rig)
    _flaky_standing(rig, lambda: s.up == MOVED_UPLINK, n=2)
    s.up, s.fresh, s.up_put = None, True, UplinkPut(state="revert_failed", why="no_handshake")
    rig.send(document(uplink=MOVED_UPLINK))
    rig.tick()                                          # перечитать не вышло, сравнение — уже читается
    assert ("uplink", "hand") not in s.closed(), "вопрос снят сравнением с непрочитанным отпечатком"
    rig.tick()
    s.up = STANDING_UPLINK                              # правка руками
    rig.tick()
    assert ("uplink", "hand") in s.closed(), "перечитанный вопрос больше не сравнивается"


def test_a_rollback_done_between_the_fact_and_the_question_is_seen(rig):
    """Откат исполнен мимо такта (внутри транзакции другого потока) и прежний не вернулся — между чтением факта
    документом и записью его вопроса: вопрос — о стоящем теперь, такт его как «правку руками» не снимает."""
    _deferred(rig)
    s, calls = rig.scene, {"n": 0}

    def pending():
        calls["n"] += 1
        if calls["n"] == 1:
            s.txn_open = False                          # журнал съеден, на диске остался новый
            return True
        return s.txn_open
    s.gwhost.reset("uplink_pending")
    s.gwhost.answer_with("uplink_pending", pending)
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK))
    assert ack is not None and ack.wait.get("uplink") == UP, ack
    rig.tick()
    assert ("uplink", "hand") not in s.closed() and _asked(rig) == ["uplink"]


def test_a_rollback_inside_a_busy_answer_leaves_the_section_comparable(rig):
    """Повторный ответ: транзакция сама откатила отложенное и отказала занятостью — журнала нет, мимо такта."""
    _deferred(rig)
    s = rig.scene

    def put(up, fresh=False, wait=20):
        s.up, s.txn_open = STANDING_UPLINK, False
        raise ApiError("busy", {"why": "applying"})
    s.gwhost.reset("uplink_put")
    s._on(s.gwhost, "gwhost", "uplink_put", put)
    with pytest.raises(ApiError):
        rig.answer("uplink", UP, True)
    _same_as_standing(rig, STANDING_UPLINK)


def _eaten_then_busy(rig):
    """Транзакция сама довела стоявший журнал, прежний не вернулся (на диске новый), затем отказала занятостью."""
    s = rig.scene

    def put(up, fresh=False, wait=20):
        s.up, s.txn_open = MOVED_UPLINK, False
        raise ApiError("busy", {"why": "applying"})
    s.gwhost.reset("uplink_put")
    s._on(s.gwhost, "gwhost", "uplink_put", put)


def test_a_failed_rollback_inside_a_busy_answer_keeps_the_question(rig):
    _deferred(rig)
    _eaten_then_busy(rig)
    with pytest.raises(ApiError):
        rig.answer("uplink", UP, True)
    rig.tick()
    s = rig.scene
    assert ("uplink", "hand") not in s.closed() and _asked(rig) == ["uplink"], "снят как правка руками"


def test_a_failed_rollback_inside_a_busy_emergency_keeps_the_question(rig):
    """Аварийная попытка такта при мёртвом аплинке после отложенного отката — та же двойная неудача."""
    _deferred(rig)
    s = rig.scene
    s.up_fact = DEAD
    rig.tick()
    _eaten_then_busy(rig)
    rig.tick(seconds=UPLINK_DEAD_S)
    assert s.calls("gwhost.uplink_put"), "аварийной попытки не было"
    rig.tick()
    assert ("uplink", "hand") not in s.closed() and _asked(rig) == ["uplink"], "снят как правка руками"


def test_a_document_with_no_question_while_the_journal_stands_is_retried(rig):
    rig.scene.txn_open = True
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK))
    assert ack is not None and ack.retry and ack.failed["uplink"].c == "busy", ack
    assert rig.scene.asked() == []
