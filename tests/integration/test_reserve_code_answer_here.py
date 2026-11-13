"""Итог аварийного кода — ответом в чате ввода или событием (agent/reserve/opening/codewin.py:
`reserve_code_in`, `reserve_code_failed`).

Ввод кода ждёт итог процесса открытия и отвечает на сообщение сам: срыв приёма, случившийся в этом
же вызове, итог администратору основы событием не говорит. Отметка «ответ — здесь» — у нити вызова:
срыв, который в это же время доделывает такт в другой нити, говорит итог событием, как прежде;
по истечении вызова отметки нет. Слова события — у шаблонов: здесь имя, адресат и поля.

Оба сервера ведёт один человек: срыв приёма в вызове ввода ему отвечает чат ввода, и «принять не
удалось» этому серверу (`hosting_failed`) ему не выпускается; срыв, доделанный тактом, — выпускается.

Цена ошибки: администратор основы получает «не подошёл» дважды — ответом и уведомлением; или ни разу,
когда итог пришёл тактом, а отметку ответа поставил чужой вызов.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.reserve.opening import codewin
from awgbot.proto import events as ev
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import ADMIN
from tests.integration._reserve_vote_common import PEER_ADMIN, box, took
from tests.integration.test_reserve_emergency_code import CODE, h4

pytestmark = pytest.mark.integration
rsv = rc.rsv
__all__ = ["box", "h4"]

WRONG = "ключ пакета: SecretBox не снялся"
ZONE = "зона: veth не поднялся"


def _pending(s) -> None:
    s.rsv_update("rsv_view", code={"pending": True, "open": False})


@pytest.mark.parametrize("reason, kind", [(WRONG, ev.evt_reserveQuorum_code_wrong),
                                          (ZONE, ev.evt_reserveQuorum_code_open_failed)], ids=["wrong", "zone"])
def test_a_failure_finished_by_another_thread_is_told_while_the_input_waits(h4, reason, kind):
    _pending(h4.s)
    took(h4.s)
    codewin._ANSWER_HERE.on = True                       # ввод кода в этой нити ждёт итог
    try:
        t = threading.Thread(target=h4.s.reserve_code_failed, args=(reason,))
        t.start()
        t.join()
    finally:
        codewin._ANSWER_HERE.on = False
    said = took(h4.s)
    assert [(n.kind, n.tg_id) for n in said] == [(kind, PEER_ADMIN)], said


def test_a_failure_in_the_waiting_thread_is_not_told(h4):
    _pending(h4.s)
    took(h4.s)
    codewin._ANSWER_HERE.on = True
    try:
        assert h4.s.reserve_code_failed(WRONG) == []
    finally:
        codewin._ANSWER_HERE.on = False
    assert took(h4.s) == [], "итог и ответом, и событием"
    assert h4.s.reserve_code_window()["open"], "окно не открыто снова"


def test_the_mark_ends_with_the_input(h4, monkeypatch):
    """Ввод с ответом отказом процесса — после него итог такта говорится событием."""
    from awgbot.infra import rsvzone
    h4.s.__dict__["_rsvopen_stop"] = lambda: None
    monkeypatch.setattr(rsvzone, "open_status", lambda: {"step": "fail", "reason": WRONG})
    took(h4.s)
    res = h4.s.reserve_code_in(PEER_ADMIN, CODE)
    assert (res["ok"], res["why"]) == (False, "wrong"), res
    assert not [n for n in took(h4.s) if n.tg_id == PEER_ADMIN], "итог и ответом, и событием"
    assert not getattr(codewin._ANSWER_HERE, "on", False), "отметка ответа пережила ввод"
    _pending(h4.s)
    h4.s.reserve_code_failed(WRONG)
    assert [n.kind for n in took(h4.s)] == [ev.evt_reserveQuorum_code_wrong]


def _one_person(h4, monkeypatch, status: dict) -> None:
    """Оба сервера ведёт один человек (по участнику); ход процесса открытия — `status`."""
    from awgbot.infra import rsvzone
    h4.s.__dict__["_rsvopen_stop"] = lambda: None
    monkeypatch.setattr(rsvzone, "open_status", lambda: dict(status))
    monkeypatch.setattr(h4.s, "reserve_self_peer_admin", lambda: True)
    took(h4.s)


@pytest.mark.parametrize("reason, why", [(WRONG, "wrong"), (ZONE, "open_failed")], ids=["wrong", "zone"])
def test_one_person_entering_the_code_is_answered_in_the_chat_without_the_failure_notice(h4, monkeypatch, reason, why):
    status = {"step": "fail", "reason": reason}
    _one_person(h4, monkeypatch, status)
    res = h4.s.reserve_code_in(int(ADMIN), CODE)
    assert (res["ok"], res["why"]) == (False, why), res
    assert h4.s.reserve_in() == "idle", "приём не сорван"
    said = took(h4.s)
    assert not [n for n in said if n.kind == ev.evt_reserveSwitch_hosting_failed], "срыв и ответом, и событием"


def test_one_person_gets_the_failure_notice_when_the_tick_finishes_the_failure(h4, monkeypatch):
    status = {"step": "launching"}
    _one_person(h4, monkeypatch, status)
    res = h4.s.reserve_code_in(int(ADMIN), CODE)
    assert res["ok"] and res["pending"] and h4.s.reserve_in() == "taking", res
    took(h4.s)
    status.update(step="fail", reason=ZONE)
    h4.s.reserve_in_tick()
    failed = [n for n in took(h4.s) if n.kind == ev.evt_reserveSwitch_hosting_failed]
    assert [(n.variant, n.tg_id, n.fields["reason"]) for n in failed] == [("aborted", int(ADMIN), ZONE)], failed
