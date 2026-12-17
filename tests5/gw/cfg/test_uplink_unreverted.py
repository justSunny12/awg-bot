"""Аплинк документа не встал: прежний не вернулся — серверу признак `unreverted`; откат отложен — окончательный
отказ без признака, откат доводит такт. Пояснения итога несут причину кодом.

Цена ошибки: сервер считает, что прежний аплинк на месте, когда у шлюза нет выхода в интернет и его бот молчит;
отложенный откат назван невернувшимся (или повторён сервером — конфиг ставится второй раз); пояснение без кода
причины — человек читает «не применилась: ошибка».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Applied, Recovered, UplinkPut
from awgbot.agent.wire.gwchan import doc
from awgbot.proto.errors import ApiError

from awgbot.agent.channels.telegram.model import TOKEN as TOKEN_WHY

from ._make import APPLIED, MOVED_UPLINK, ROLLED_BACK, TOKEN, document, link_conf


def _accept(rig, put):
    """Документ 5 ставит аплинк, исход — `put`; ответ — ответ на документ."""
    rig.scene.up_put = put
    before = len(rig.scene.acks())
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    return rig.scene.acks()[before:]


def test_a_failed_revert_marks_the_uplink_unreverted(rig):
    [ack] = _accept(rig, UplinkPut(state="revert_failed", why="no_handshake", back_why="DUMMY"))
    assert ack.gen == 5 and ack.failed["uplink"].c == "uplink_down" and ack.unreverted == ("uplink",), ack
    assert ack.retry is False, ack


@pytest.mark.parametrize("state", ["reverted", "refused", "revert_pending"])
def test_a_returned_untouched_or_pending_uplink_carries_no_mark(rig, state):
    [ack] = _accept(rig, UplinkPut(state=state, why="DUMMY"))   # type: ignore[arg-type]
    assert "uplink" in ack.failed and ack.unreverted == () and ack.retry is False, ack


def test_a_deferred_revert_is_finished_by_the_tick_and_told(rig):
    """Откат отложен: отказ окончательный (повтор того же документа поставил бы конфиг второй раз), откат доводит
    такт — исход событием; присланное — в записи."""
    [ack] = _accept(rig, UplinkPut(state="revert_pending", why="no_handshake"))
    assert ack.failed["uplink"].c == "uplink_down", ack
    rig.scene.recovered = Recovered(ok=True, interrupted=False)
    rig.tick()
    assert rig.events.of(ROLLED_BACK) and rig.held() is not None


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


def test_a_foreign_tunnel_is_a_final_refusal_with_its_code(rig):
    """Посторонний туннель на шлюзе — окончательный отказ раздела кодом `uplink_foreign`: сервер не повторяет его
    тем же документом, карточка называет причину."""
    [ack] = _accept(rig, UplinkPut(state="refused", why="uplink_foreign"))
    assert ack.failed["uplink"].c == "host" and ack.failed["uplink"].k == "uplink_foreign", ack
    assert ack.retry is False and ack.unreverted == (), ack


@pytest.mark.parametrize("put,code,reason", [
    (UplinkPut(state="refused", why="conf_rejected"), "uplink_refused", "conf_rejected"),
    (UplinkPut(state="refused", why="uplink_foreign"), "uplink_refused", "uplink_foreign"),
    (UplinkPut(state="revert_failed", why="no_handshake", back_why="uplink_write"), "uplink_revert_failed",
     "uplink_write"),
])
def test_an_uplink_note_carries_the_plumbing_code(rig, put, code, reason):
    s = rig.scene
    s.up, s.phase, s.up_put = None, "done", put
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
    [ack] = _accept(rig, put)
    why = ack.failed["uplink"]
    assert (why.c, why.k, why.d) == ("uplink_down", key, said), why
