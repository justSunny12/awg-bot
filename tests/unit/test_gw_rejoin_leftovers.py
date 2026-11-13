"""
Новое подключение шлюза командой поверх прошлого, которое не довели до конца:
остаток смены ключей линка и очередь неушедших ответов на документ — о прошлом
сервере, у нового подключения их нет.

Прошлая смена ключей дошла до переключения, а её сервера на тех ключах больше
нет (слот сняли в 90 с после переключения, подключение командой отменили или оно
истекло после link_go): запись перехода стоит в «переключился, жду сервера» или
«вернулся, ищу», и поиск на мёртвом линке идёт без срока. Цена ошибки: смена
ключей после кода нового подключения получает отказ «идёт другая смена ключей»,
терминал стоит на «ставлю постоянные ключи», через час подключение истекает —
и так каждая новая команда в течение суток; поиск прошлой смены перекладывает
конфиг линка поверх линка по токену. Очередь ответов прошлому серверу уходит
первыми словами первой обычной сессии с новым и даёт ему ложные уведомления.

Смена, которую ведёт человек (вопрос висит), не вытесняется молча: сообщение
приглашения правится, как при любом более новом запросе.
"""
from __future__ import annotations

import time

import pytest

from awgbot.domain.gateway.cfg import rekey as gwrekey
from tests.unit import _link_txn_common as _c
from tests.unit import test_gw_join_agent as _ja
from tests.unit._link_txn_common import _msg, _next_conf, _switched
from awgbot.domain.gateway.agentmods import gw

pytestmark = pytest.mark.unit

conf_dir, svc, clock, host = _c.conf_dir, _c.svc, _c.clock, _c.host
joinrun = _ja.joinrun

JOIN_RID = "feedc0de0001"
STALE_ACK = {"gen": 3, "hash": "DUMMY-HASH", "applied": [], "declined": {"uplink": "DUMMY-FP"}}


def _left(svc, host, clock, state: str) -> None:
    """Прошлая смена ключей дошла до переключения, сервера на тех ключах нет."""
    _switched(svc, host, clock)
    if state == "back":
        host.alive = False
        clock.at(gwrekey.SWITCH_SECONDS + 10)
        svc.rekey_tick()                               # 90 с без ответа — назад и поиск
    assert host.txn()["state"] == state
    host.alive = True                                  # линк нового подключения жив


def _join_keys(svc, host, rid: str = JOIN_RID) -> dict:
    conf, _, _ = _next_conf(host)
    return svc.rekey_next_in({**_msg(conf, rid), "auto": "join"})


def _join_cmd(joinrun) -> int:
    tjoin, _jf, _calls, _rc = joinrun
    return tjoin.cmd_join(_ja._token(expires=int(time.time()) + 3600))


# ── смена ключей после кода ──────────────────────────────────────────────────

@pytest.mark.parametrize("state", ["switched", "back"])
def test_the_keys_of_a_new_connection_displace_an_abandoned_switch(svc, host, clock, state):
    _left(svc, host, clock, state)
    res = _join_keys(svc, host)
    assert res["reply"] == {"id": JOIN_RID, "state": "ready", "error": ""}, res
    st = host.txn()
    assert (st["id"], st["state"], st.get("auto")) == (JOIN_RID, "ready", "join"), st
    assert "rekey.prev" not in host.etc_files(), "конфиг прошлой смены пережил новое подключение"
    assert svc.rekey_tick_every() == 0, "поиск прошлой смены идёт поверх нового подключения"
    assert svc.rekey_go({"id": JOIN_RID})["ok"] is True


@pytest.mark.parametrize("state", ["switched", "back"])
def test_a_rekey_without_the_join_still_waits_for_the_abandoned_switch(svc, host, clock, state):
    """Вытесняют только ключи подключения командой: смена по кнопке посреди
    чужого перехода — по-прежнему отказ, переход не тронут."""
    _left(svc, host, clock, state)
    conf, _, _ = _next_conf(host)
    assert svc.rekey_next_in({**_msg(conf, JOIN_RID), "auto": "i1"})["reply"]["state"] == "declined"
    assert svc.rekey_next_in(_msg(conf, JOIN_RID))["reply"]["state"] == "declined"
    assert host.txn()["state"] == state and host.txn()["id"] != JOIN_RID


def test_a_hanging_question_is_replaced_by_the_join_keys_not_silently(svc, host):
    conf, _, _ = _next_conf(host)
    svc.rekey_next_in(_msg(conf))
    gw(svc).cfg.rekey.mark_msg(5, 77)
    res = _join_keys(svc, host)
    assert res["replaced"] == [5, 77] and res["reply"]["state"] == "ready", res


# ── команда подключения ──────────────────────────────────────────────────────

@pytest.mark.parametrize("state", ["switched", "back"])
def test_the_join_command_removes_an_abandoned_switch_and_its_files(svc, host, clock, joinrun, state):
    _left(svc, host, clock, state)
    assert _join_cmd(joinrun) == 0
    assert host.txn() == {}
    assert not {"link.txn", "rekey.next", "rekey.prev"} & host.etc_files(), host.etc_files()


def test_the_join_command_keeps_a_hanging_question(svc, host, joinrun):
    """Вопрос человеку — его решит ключ нового подключения (с правкой сообщения),
    а не команда молча."""
    conf, _, _ = _next_conf(host)
    svc.rekey_next_in(_msg(conf))
    gw(svc).cfg.rekey.mark_msg(5, 77)
    before = host.txn()
    assert _join_cmd(joinrun) == 0
    assert host.txn() == before and "rekey.next" in host.etc_files()


def test_a_join_command_whose_link_did_not_come_up_leaves_the_switch(svc, host, clock, joinrun, monkeypatch):
    from awgbot.infra import gwguard
    _left(svc, host, clock, "back")
    before = host.txn()
    monkeypatch.setattr(gwguard, "join_link", lambda conf, port, script="": (False, "DUMMY"))
    assert _join_cmd(joinrun) == 1
    assert host.txn() == before and {"rekey.next", "rekey.prev"} <= host.etc_files()


# ── очередь ответов на документ ──────────────────────────────────────────────

def test_the_answers_queued_for_the_previous_server_do_not_reach_the_new_one(svc, host):
    svc.cfg_ack_pending_put(STALE_ACK)
    assert svc.cfg_ack_pending_get()
    assert _join_keys(svc, host)["reply"]["state"] == "ready"
    assert svc.cfg_ack_pending_get() == {}, "ответ прошлому серверу уйдёт новому первым словом"


def test_the_queue_stays_for_a_rekey_of_the_same_server(svc, host):
    svc.cfg_ack_pending_put(STALE_ACK)
    conf, _, _ = _next_conf(host)
    svc.rekey_next_in(_msg(conf))
    svc.rekey_answer(True)
    assert svc.cfg_ack_pending_get()["gen"] == 3


def test_the_queue_stays_when_the_join_keys_are_refused(svc, host):
    svc.cfg_ack_pending_put(STALE_ACK)
    res = svc.rekey_next_in({"t": "link_next", "id": JOIN_RID, "conf": "[Interface]\n", "auto": "join"})
    assert res["reply"]["state"] == "declined"
    assert svc.cfg_ack_pending_get()["gen"] == 3
