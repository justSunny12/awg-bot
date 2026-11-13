"""Модуль документа конфигурации шлюза агента (`agent/gw/cfg`): правило «молча или
вопрос», памятка «оставить своё», вопрос и его снятие, очередь вопросов, очередь
ответа серверу, смена ключей линка (ответ человека, отзыв, такт) и наблюдение
«аплинк мёртв» — на стенде с подставными соседями.

Записи — те же ключи и та же форма, что у прежнего агента: их читают прежние
экраны и прежняя копия базы.
"""
from __future__ import annotations

import json
import threading
import time

import pytest

from awgbot.agent.gw.cfg import _rekey, _rksearch, _uplink
from awgbot.agent.gw.cfg._decide import GWCFG_KEEP_KEY, GWCFG_PENDING_KEY, GWCFG_WAIT_KEY
from awgbot.common.gwchan import gwcfg
from tests.gwdocstand import Stand

pytestmark = pytest.mark.unit

MAIL = {"login": "gw@example.org", "password": "DUMMY-pass", "imap_host": "imap.example.org", "imap_port": 993,
        "smtp_host": "smtp.example.org", "smtp_port": 465}


class _Acc:
    login, password = "own@example.org", "DUMMY-own"
    imap_host, imap_port, smtp_host, smtp_port = "imap.example.org", 993, "smtp.example.org", 465


@pytest.fixture()
def st() -> Stand:
    return Stand()


# ── молча или вопрос ─────────────────────────────────────────────────────────

def test_a_stub_mailbox_takes_the_server_value_silently(st):
    assert st.cfg().decide("mail", MAIL) == ("apply", gwcfg.mail_print(MAIL))


def test_an_own_mailbox_that_differs_is_a_question_and_the_same_one_is_nothing(st):
    c = st.cfg()
    st.svc.account = _Acc()
    assert c.decide("mail", MAIL)[0] == "ask"
    own = {"login": _Acc.login, "password": _Acc.password, "imap_host": _Acc.imap_host, "imap_port": 993,
           "smtp_host": _Acc.smtp_host, "smtp_port": 465}
    assert c.decide("mail", own)[0] == "same"


def test_a_held_question_keeps_the_value_and_prints_in_the_former_keys(st):
    c = st.cfg()
    st.svc.account = _Acc()
    verdict, server = c.decide("mail", MAIL)
    c.hold("mail", MAIL, server, 7, "abcd")
    assert json.loads(st.db.state[GWCFG_PENDING_KEY]) == {"mail": MAIL}
    wait = json.loads(st.db.state[GWCFG_WAIT_KEY])
    assert wait == {"mail": {"mine": c.mail_print(), "server": server, "gen": 7, "hash": "abcd"}}
    assert c.questions() == ["mail"]
    c.release("mail")
    assert st.db.state[GWCFG_PENDING_KEY] == "" and st.db.state[GWCFG_WAIT_KEY] == ""


def test_the_uplink_config_waits_in_a_file_and_not_in_the_base(st):
    c = st.cfg()
    value = {"conf": "[Interface]\nPrivateKey = DUMMY\n", "pubkey": "DUMMY-pub", "prev_pubkey": ""}
    c.hold("uplink", value, "srv", 1, "h")
    assert "conf" not in json.loads(st.db.state[GWCFG_PENDING_KEY])["uplink"]
    assert c.pending()["uplink"]["conf"] == value["conf"]
    c.release("uplink")
    assert "uplink.pending" not in st.svc.files


def test_keeping_the_own_value_is_remembered_by_the_server_print(st):
    c = st.cfg()
    st.svc.account = _Acc()
    _, server = c.decide("mail", MAIL)
    c.hold("mail", MAIL, server, 3, "h3")
    ans = c.answer("mail", False)
    assert ans["ok"] and ans["accepted"] is False and ans["print"] == server and ans["gen"] == 3
    assert json.loads(st.db.state[GWCFG_KEEP_KEY]) == {"mail": server}
    assert c.decide("mail", MAIL)[0] == "declined", "тот же серверный отпечаток спросили снова"
    assert c.answer_ack(ans) == gwcfg.ack_build(3, "h3", declined={"mail": server})


def test_an_answer_without_a_question_is_not_ok(st):
    ans = st.cfg().answer("mail", True)
    assert ans["ok"] is False and ans["gen"] == 0 and st.cfg().answer_ack(ans) is None


def test_a_question_whose_standing_value_was_edited_by_hand_drops_on_the_way(st):
    c = st.cfg()
    st.svc.account = _Acc()
    _, server = c.decide("mail", MAIL)
    c.hold("mail", MAIL, server, 1, "h")
    st.svc.account = None                         # ящик сняли руками — отпечаток стоящего другой
    assert c.questions() == [] and c.wait() == {}


def test_the_link_keys_come_first_in_the_queue_and_the_keep_section_by_its_name(st):
    c = st.cfg()
    st.svc.account = _Acc()
    st.svc.rk = {"id": "a1", "state": "asked"}
    st.svc.keep_sec = "keep_dev"
    c.hold("mail", MAIL, c.decide("mail", MAIL)[1], 1, "h")
    assert c.questions() == ["link", "mail", "keep_dev"]


# ── очередь ответа серверу ───────────────────────────────────────────────────

def test_the_ack_queue_keeps_the_order_and_the_last_eight(st):
    c = st.cfg()
    for n in range(10):
        c.ack_pending_put({"gen": n})
    assert c.ack_pending_get()["gen"] == 2 and c.ack_pending_get()["at"] == st.clock.moment()
    c.ack_pending_clear()
    assert c.ack_pending_get()["gen"] == 3
    for _ in range(7):
        c.ack_pending_clear()
    assert c.ack_pending_get() == {} and st.db.state["gwcfg_ack_pending"] == ""


# ── смена ключей линка ───────────────────────────────────────────────────────

def test_an_accepted_invitation_is_ready_and_a_declined_one_is_a_mark(st):
    c = st.cfg()
    st.svc.rk = {"id": "a1", "state": "asked", "fp": "ab12"}
    assert c.rekey.question() == {"section": "link", "fp": "ab12", "carries": False}
    assert c.rekey.answer(True) == {"id": "a1", "state": "ready", "error": ""}
    assert st.svc.rk["state"] == "ready" and c.rekey.question() is None
    st.svc.rk = {"id": "a2", "state": "asked"}
    st.svc.files["rekey.next"] = "x"
    assert c.rekey.answer(False)["state"] == "declined"
    assert st.svc.rk["state"] == "declined" and "rekey.next" not in st.svc.files


def test_a_withdrawn_invitation_returns_its_message(st):
    c = st.cfg()
    st.svc.rk = {"id": "a1", "state": "ready", "msg": [5, 6], "auto": "join"}
    assert c.rekey.cancel({"id": "zz"}) is None and st.svc.rk
    assert c.rekey.cancel({"id": "a1"}) == {"msg": [5, 6], "fp": "", "auto": "join"} and st.svc.rk == {}


def test_a_go_that_is_not_ready_touches_nothing(st):
    st.svc.rk = {"id": "a1", "state": "asked"}
    out = st.cfg().rekey.go({"id": "a1"})
    assert out["ok"] is False and out.get("quiet") and st.svc.rk == {"id": "a1", "state": "asked"}


def test_an_old_decline_mark_is_dropped_by_the_tick(st, monkeypatch):
    c = st.cfg()
    st.svc.rk = {"id": "a1", "state": "declined", "at": 1000.0}
    monkeypatch.setattr(time, "time", lambda: 1000.0 + _rksearch.DECLINED_KEEP - 1)
    c.rekey.tick()
    assert st.svc.rk["state"] == "declined"
    monkeypatch.setattr(time, "time", lambda: 1000.0 + _rksearch.DECLINED_KEEP + 1)
    c.rekey.tick()
    assert st.svc.rk == {}


def test_the_tick_does_not_wait_for_the_lock_held_by_another_flow(st, monkeypatch):
    c = st.cfg()
    st.svc.rk = {"id": "a1", "state": "declined", "at": 1.0}
    monkeypatch.setattr(time, "time", lambda: _rksearch.DECLINED_KEEP * 10.0)
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with _rekey.RK_LOCK:
            held.set()
            done.wait()
    t = threading.Thread(target=hold)
    t.start()
    held.wait()
    try:
        assert c.rekey.tick() == {"say": "", "msg": None}
        assert st.svc.rk["state"] == "declined", "такт ждал замка или писал мимо него"
    finally:
        done.set()
        t.join()
    c.rekey.tick()
    assert st.svc.rk == {}


def test_the_tick_period_follows_the_state(st):
    c = st.cfg()
    for state, every in (("switched", _rksearch.TICK_SWITCHED), ("back", _rksearch.TICK_SEARCH), ("asked", 0)):
        st.svc.rk = {"state": state}
        assert c.rekey.tick_every() == every


# ── «аплинк мёртв» — наблюдением, в памяти модуля ────────────────────────────

def test_the_uplink_is_dead_only_after_the_whole_window_and_unknown_does_not_start_it(st, monkeypatch):
    c = st.cfg()
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    st.guard.hs = ("unknown", None)
    assert c.uplink.observe() is False and c.uplink.dead_since is None
    st.guard.hs = ("never", None)
    assert c.uplink.observe() is False and c.uplink.dead_since == 100.0
    now[0] += _uplink.UPLINK_DEAD_SECONDS - 1
    assert c.uplink.observe() is False
    now[0] += 1
    assert c.uplink.observe() is True
    st.guard.hs = ("ok", float(_uplink.UPLINK_ALIVE_SECONDS))
    assert c.uplink.observe() is False and c.uplink.dead_since is None


def test_two_documents_of_one_module_share_the_uplink_observation(st, monkeypatch):
    c = st.cfg()
    monkeypatch.setattr(time, "monotonic", lambda: 50.0)
    st.guard.hs = ("absent", None)
    c.uplink.observe()
    assert c.uplink is c.uplink and c.uplink.dead_since == 50.0
    assert st.cfg().uplink.dead_since is None, "наблюдение одного модуля видно другому"
