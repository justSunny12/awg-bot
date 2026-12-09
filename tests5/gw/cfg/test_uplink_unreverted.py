"""«Применить» аплинк на шлюзе: прежний не вернулся — серверу признак `unreverted`; откат отложен — вопрос остаётся,
серверу ничего. Пояснения итога несут причину кодом.

Цена ошибки: сервер считает, что прежний аплинк на месте, когда у шлюза нет выхода в интернет и его бот молчит;
отложенный откат закрывает вопрос и шлёт серверу «прежний возвращён», которого ещё нет; пояснение без кода причины —
человек читает «не применилась: ошибка».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Applied, UplinkPut
from awgbot.agent.wire.gwchan import doc, prints
from awgbot.proto.errors import ApiError

from awgbot.agent.channels.telegram.model import TOKEN as TOKEN_WHY

from ._make import APPLIED, MOVED_UPLINK, TOKEN, document, link_conf

UP = prints.uplink_print(MOVED_UPLINK)


def _accept(rig, put):
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    before = len(rig.scene.acks())
    rig.scene.up_put = put
    with pytest.raises(ApiError) as e:
        rig.answer("uplink", UP, True)
    return e.value, rig.scene.acks()[before:]


def test_a_failed_revert_marks_the_uplink_unreverted(rig):
    _err, [ack] = _accept(rig, UplinkPut(state="revert_failed", why="no_handshake", back_why="DUMMY"))
    assert ack.gen == 5 and ack.failed["uplink"].c == "uplink_down" and ack.unreverted == ("uplink",), ack


@pytest.mark.parametrize("state", ["reverted", "refused"])
def test_a_returned_or_untouched_uplink_carries_no_mark(rig, state):
    _err, [ack] = _accept(rig, UplinkPut(state=state, why="DUMMY"))   # type: ignore[arg-type]
    assert "uplink" in ack.failed and ack.unreverted == (), ack


def test_a_deferred_revert_keeps_the_question_and_answers_nothing(rig):
    err, acks = _accept(rig, UplinkPut(state="revert_pending", why="no_handshake"))
    assert (err.name, err.data.get("why")) == ("failed", "uplink_revert_pending")
    assert acks == [], "серверу сказано до итога отката"
    assert ("uplink", "answered") not in rig.scene.closed()
    rig.tick()                                          # такт довёл откат
    rig.scene.up_put = UplinkPut(state="applied")
    assert rig.answer("uplink", UP, True).accepted is True, "на оставшийся вопрос нельзя ответить"
    assert rig.scene.acks()[-1].applied == ("uplink",)


# ── причина в пояснениях итога ───────────────────────────────────────────────
def _note(rig, code):
    return next(n for e in rig.events.of(APPLIED) for n in e.fields["notes"] if n["code"] == code)


def test_an_env_note_carries_the_reason_of_the_refusal(rig):
    rig.scene.applied = Applied(state="failed", changed=("link",), how=None, why="no_handshake", detail="DUMMY")
    rig.send(document(link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))))
    n = _note(rig, "env_failed")
    assert (n["reason"], n["key"], n["n"], n["os"]) == ("link_down", "no_handshake", 90, "DUMMY"), n


def test_a_bot_note_carries_the_reason(rig):
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": TOKEN_WHY})
    rig.send(document(bot=doc.BotSec(p="telegram", token=TOKEN)))
    assert _note(rig, "bot_failed")["reason"] == "bot_refused"


@pytest.mark.parametrize("put,code,reason", [
    (UplinkPut(state="refused", why="conf_rejected"), "uplink_refused", "conf_rejected"),
    (UplinkPut(state="revert_failed", why="no_handshake", back_why="uplink_write"), "uplink_revert_failed",
     "uplink_write"),
])
def test_a_silent_uplink_note_carries_the_plumbing_code(rig, put, code, reason):
    s = rig.scene
    s.up, s.fresh, s.up_put = None, True, put
    rig.send(document(uplink=MOVED_UPLINK))
    assert _note(rig, code)["reason"] == reason


@pytest.mark.parametrize("env_fail,code,reason,key", [
    ("unreverted", "env_unreverted", "link_down", "no_handshake"),
    ("host", "env_failed", "host", "DUMMY"),
])
def test_every_env_note_carries_the_reason(rig, env_fail, code, reason, key):
    """Самый тяжёлый исход (откат не вернул прежнее) и отказ службы хоста — тоже с причиной, а не «ошибка»."""
    if env_fail == "host":
        rig.scene.fail["gwhost.apply"] = ApiError("failed", {"why": "DUMMY"})
    else:
        rig.scene.applied = Applied(state="failed", changed=("link",), how=None, why="no_handshake", detail="DUMMY",
                                    back="link_restore")
    rig.send(document(link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))))
    n = _note(rig, code)
    assert (n["reason"], n["key"]) == (reason, key), n


# ── почему не вернулся прежний — серверу ────────────────────────────────────
@pytest.mark.parametrize("put,key,said", [
    (UplinkPut(state="revert_failed", why="no_handshake", detail="NEW", back_why="uplink_write", back_detail="OLD"),
     "uplink_write", "OLD"),
    (UplinkPut(state="revert_failed", why="no_handshake", detail="NEW", back_detail="OLD"), "no_handshake", "NEW"),
])
def test_the_server_hears_why_the_previous_uplink_did_not_return(rig, put, key, said):
    _err, [ack] = _accept(rig, put)
    why = ack.failed["uplink"]
    assert (why.c, why.k, why.d) == ("uplink_down", key, said), why
