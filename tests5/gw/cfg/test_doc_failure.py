"""Сбой посреди документа и аварийный аплинк при сменившемся вопросе.

Цена ошибки: исключение в разделе или в записи итога оставляло сервер без ответа до его сверки — документ не дошёл,
а сервер этого не знает; такт аплинка, снявший вопрос нового документа и ответивший «применено» на прежний, —
сервер счёл бы новый аплинк поставленным, а вопрос человеку пропал бы.
"""
from __future__ import annotations

from awgbot.agent.gw.cfg import apply as apply_mod
from awgbot.agent.gw.cfg import decide
from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.agent.wire.gwchan import prints

from ._docs import uplink
from ._make import DEAD, EMERGENCY, MOVED_UPLINK, Rig, body_of, document


def _crash_ack(rig: Rig, d):
    ack = rig.send(d)
    assert ack is not None, "на сбой документа ответа нет"
    assert ack.retry is True and set(ack.failed) == {"*"} and ack.applied == (), ack
    assert (ack.gen, ack.hash) == (d.gen, d.hash), "ответ не на этот документ"
    return ack


def test_an_exception_in_a_section_answers_retry_for_the_whole_document(rig):
    rig.scene.fail["gwhost.apply"] = RuntimeError("DUMMY")
    ack = _crash_ack(rig, document(gen=11))
    assert ack.failed["*"].c == "unknown"


def test_an_exception_while_recording_the_outcome_answers_retry(rig, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(apply_mod, "_states", boom)
    _crash_ack(rig, document(gen=12))


def test_an_unreadable_phase_answers_retry_without_touching_the_host(rig):
    rig.scene.join.reset("phase").raises("phase", RuntimeError("DUMMY database"))
    ack = rig.send(document(gen=13))
    assert ack is not None and ack.retry is True and ack.failed["*"].c == "unknown", ack
    assert rig.scene.journal == [] or all(not n.startswith("gwhost.") for n in rig.scene.journal)


def test_without_a_usable_print_a_crash_is_only_logged(rig, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(apply_mod, "run", boom)
    before = len(rig.scene.acks())
    body = dict(body_of(document(gen=14)))
    body.pop("hash", None)
    rig.part().words()["cfg"](body)
    assert rig.scene.acks()[before:] == []


def test_the_emergency_tick_keeps_a_question_that_changed_meanwhile(rig):
    other = uplink("wg3.example.org:43125")
    ack = rig.send(document(gen=9, uplink=MOVED_UPLINK))
    assert ack is not None and "uplink" in ack.wait, ack
    rig.scene.up_fact = DEAD
    rig.tick()
    put = rig.scene._uplink_put
    ctx = rig.st.api._ctx

    def put_while_a_new_document_asks(up, fresh=False, wait=20):
        decide.hold(ctx, "uplink", decide.uplink_value(other), "", prints.uplink_print(other), 10, "a" * 16)
        return put(up, fresh, wait)
    rig.scene.gwhost.reset("uplink_put")
    rig.scene._on(rig.scene.gwhost, "gwhost", "uplink_put", put_while_a_new_document_asks)
    before = len(rig.scene.acks())
    rig.tick(seconds=UPLINK_DEAD_S)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1
    assert len(rig.events.of(EMERGENCY)) == 1, "событие о поставленном аплинке пропало"
    assert [a for a in rig.scene.acks()[before:] if "uplink" in a.applied] == [], "«применено» ушло на прежний документ"
    wait, _ = decide.held(ctx, "uplink")
    assert wait is not None and wait["server"] == prints.uplink_print(other), "вопрос нового документа снят"
