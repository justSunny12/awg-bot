"""Повтор `upd` тем же номером — ответ по записи, а не вторая установка: идут проверки или установка — `accepted`,
итог — тот же ответ с той же причиной; принятый откат молчит (свой ответ у него будет). Запись повтор не меняет.
Другой номер после итога — новая команда.

Цена ошибки: сервер переспрашивает команду при каждом переподключении шлюза — второй ответ «принято» вместо итога
откатил бы весь парк по сроку, а вторая установка перезапустила бы шлюз без причины.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.upd import run as upd_run
from awgbot.agent.gw.upd.store import Store
from awgbot.agent.updates.model import Install

from ._make import SERVER, STAND, TARGET, TARGET_V, UPD_ID, UPD_ID2, applied, installed_as, restart, upd_word


def _store(w) -> Store:
    return Store(w.st.kernel, clock=w.st.base.clock)


def _put(w, state: str, reason: str = "") -> dict:
    """Запись команды UPD_ID к TARGET в состоянии `state`."""
    store = _store(w)
    with store.tx():
        store.put({"id": UPD_ID, "target": TARGET, "digest": "", "why": "fleet", "hold": True, "tries": 0,
                   "prev": "v" + STAND, "step": TARGET, "state": state, "reason": reason, "proc": "", "at": ""})
    return store.cmd()


def test_a_repeat_while_checking_is_accepted_and_changes_nothing(w):
    w.p.word("upd", upd_word())
    before = _store(w).cmd()
    assert before["state"] == "checking"
    w.p.word("upd", upd_word())
    assert w.scene.acks() == [(UPD_ID, "accepted", "")] and _store(w).cmd() == before


def test_a_repeat_to_the_new_process_waiting_for_the_guard_is_accepted_then_done_once(w):
    applied(w.st, w.scene, w.p)
    installed_as(w.mp, w.scene, TARGET_V)
    p2 = restart(w.st, w.scene, w.p)
    told, polls = len(w.scene.acks(UPD_ID)), []

    def install() -> Install:
        polls.append(1)
        if len(polls) == 1:
            p2.word("upd", upd_word())
        return Install(busy=False, guard=len(polls) == 1, jobs=())
    w.scene.updates.reset("install").answer_with("install", install)
    p2.part.opened(SERVER)
    upd_run.once(p2.api._ctx, p2.stop)
    assert [a[1] for a in w.scene.acks(UPD_ID)[told:]] == ["accepted", "done"]
    assert len(w.scene.applies()) == 1, "повтор команды поставил выпуск второй раз"


@pytest.mark.parametrize("state, reason", [("done", ""), ("failed", "fetch"), ("refused", "busy"),
                                           ("rolled_back", "silent"), ("reverted", ""), ("revert_failed", "revert")])
def test_a_repeat_after_the_outcome_is_the_same_answer_without_an_install(w, state, reason):
    before = _put(w, state, reason)
    w.p.word("upd", upd_word())
    upd_run.once(w.p.api._ctx, w.p.stop)
    assert w.scene.acks() == [(UPD_ID, state, reason)]
    assert _store(w).cmd() == before and w.scene.applies() == []


def test_a_repeat_during_an_accepted_revert_is_silent(w):
    before = _put(w, "reverting")
    w.p.word("upd", upd_word())
    assert w.scene.acks() == [], "на повтор команды отвечено, хотя идёт её откат"
    assert _store(w).cmd() == before


@pytest.mark.parametrize("state", ["done", "failed", "reverted"])
def test_another_number_after_the_outcome_is_a_new_command(w, state):
    _put(w, state)
    w.p.word("upd", upd_word(UPD_ID2))
    got = _store(w).cmd()
    assert (got["id"], got["state"]) == (UPD_ID2, "checking")
