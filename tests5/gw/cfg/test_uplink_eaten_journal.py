"""Журнал отката аплинка, стоявший до `uplink_put`, транзакция доводит сама (прежний может не вернуться), а свой исход
говорит о новом конфиге: откат к стоящему, отказ скрипта, занятость. Журнал стоял и исчез — вопрос о том, что стоит
теперь; журнала до вызова не было — транзакция стоящее не трогала, и после отказа нет ни чтений хоста, ни базы.

Цена ошибки: вопрос с отпечатком прежнего такт снимает как «правку руками», сервер ждёт ответа и документ не
повторит — вопрос не вернётся; лишние чтения — два вызова службы хоста и чтения базы каждым тактом, пока идёт
применение (до четверти часа).
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.agent.gw.cfg.store import Store
from awgbot.agent.gw.host.model import UplinkPut
from awgbot.proto.errors import ApiError

from ._make import DEAD, MOVED_UPLINK, document
from .test_uplink_deferred import UP, _asked, _deferred

OUTCOMES = ["reverted", "refused", "busy"]


def _eaten_then(rig, outcome):
    """`uplink_put` доводит стоявший журнал, прежний не вернулся (на диске новый), и отвечает исходом `outcome`."""
    s = rig.scene

    def put(up, fresh=False, wait=20):
        s.up, s.txn_open = MOVED_UPLINK, False
        if outcome == "busy":
            raise ApiError("busy", {"why": "applying"})
        return UplinkPut(state=outcome, why="no_handshake" if outcome == "reverted" else "conf_rejected")
    s.gwhost.reset("uplink_put")
    s._on(s.gwhost, "gwhost", "uplink_put", put)


def _kept(rig):
    s = rig.scene
    assert ("uplink", "hand") not in s.closed() and _asked(rig) == ["uplink"], "снят как правка руками"


@pytest.mark.parametrize("outcome", OUTCOMES)
def test_an_emergency_that_eats_the_journal_keeps_the_question(rig, outcome):
    _deferred(rig)
    s = rig.scene
    s.up_fact = DEAD
    rig.tick()
    _eaten_then(rig, outcome)
    rig.tick(seconds=UPLINK_DEAD_S)
    assert s.calls("gwhost.uplink_put"), "аварийной попытки не было"
    rig.tick()
    _kept(rig)


def _journal_after_the_check(rig):
    """Журнал встаёт (транзакция другого потока, откат отложен) после проверки раздела, до `uplink_put`: в момент
    чтения стоящего аплинка."""
    s, left = rig.scene, {"n": 1}

    def conf():
        if left["n"]:
            left["n"] -= 1
            s.txn_open = True
        return s.up
    s.gwhost.reset("uplink_conf")
    s.gwhost.answer_with("uplink_conf", conf)


@pytest.mark.parametrize("outcome", OUTCOMES)
def test_a_document_emergency_that_eats_the_journal_keeps_the_question(rig, outcome):
    s = rig.scene
    s.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    _journal_after_the_check(rig)
    _eaten_then(rig, outcome)
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK))
    assert ack is not None and ack.wait.get("uplink") == UP and s.calls("gwhost.uplink_put"), ack
    rig.tick()
    _kept(rig)


# ── журнала не было ──────────────────────────────────────────────────────────

def _watch_after_put(rig, monkeypatch):
    """`uplink_put` отказывает занятостью, ничего не тронув; считаются чтения стоящего, журнала и вопросов после него."""
    s, seen = rig.scene, {"put": False, "uplink_conf": 0, "uplink_pending": 0, "wait": 0}

    def put(up, fresh=False, wait=20):
        seen["put"] = True
        raise ApiError("busy", {"why": "applying"})
    s.gwhost.reset("uplink_put")
    s._on(s.gwhost, "gwhost", "uplink_put", put)

    def counted(name, real):
        def read(*a, **kw):
            if seen["put"]:
                seen[name] += 1
            return real(*a, **kw)
        return read
    for name, real in (("uplink_conf", lambda: s.up), ("uplink_pending", lambda: s.txn_open)):
        s.gwhost.reset(name)
        s.gwhost.answer_with(name, counted(name, real))
    monkeypatch.setattr(Store, "wait", counted("wait", Store.wait))
    return seen


def test_a_busy_answer_without_a_journal_reads_nothing(rig, monkeypatch):
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    seen = _watch_after_put(rig, monkeypatch)
    with pytest.raises(ApiError):
        rig.answer("uplink", UP, True)
    assert seen["put"] and (seen["uplink_conf"], seen["uplink_pending"], seen["wait"]) == (0, 0, 0), seen
    _kept(rig)


def test_a_busy_emergency_without_a_journal_reads_nothing(rig, monkeypatch):
    s = rig.scene
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    s.up_fact = DEAD
    rig.tick()
    seen = _watch_after_put(rig, monkeypatch)
    rig.tick(seconds=UPLINK_DEAD_S)
    assert seen["put"] and (seen["uplink_conf"], seen["uplink_pending"], seen["wait"]) == (0, 0, 0), seen
    _kept(rig)


def test_a_busy_document_emergency_without_a_journal_reads_no_host(rig, monkeypatch):
    s = rig.scene
    s.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    seen = _watch_after_put(rig, monkeypatch)
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK))
    assert ack is not None and ack.wait.get("uplink") == UP, ack
    assert seen["put"] and (seen["uplink_conf"], seen["uplink_pending"]) == (0, 0), seen
