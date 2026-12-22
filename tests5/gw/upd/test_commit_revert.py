"""Фиксация и откат набора по командам сервера: `upd_commit` снимает удержание прежнего, `upd_revert` возвращает
прежний выпуск (снимок 5.x); откат, которому не на что вернуться, — `revert_failed`.

Цена ошибки: удержание прежнего не снято — каталог прежнего выпуска лежит на шлюзе вечно; откат набора «прошёл», а
шлюз на новой версии — набор считает парк согласованным; сервер не узнаёт, что шлюз вернулся.
"""
from __future__ import annotations

from awgbot.agent.gw.upd.store import Store
from awgbot.proto.errors import ApiError

from ._make import SERVER, STAND, TARGET_V, UPD_ID, UPD_ID2, applied, installed_as, restart, server_word


def _done(w):
    applied(w.st, w.scene, w.p)
    installed_as(w.mp, w.scene, TARGET_V)
    p2 = restart(w.st, w.scene, w.p)
    p2.part.opened(SERVER)
    assert p2.until(lambda: w.scene.acks(UPD_ID)[-1][1] == "done")
    return p2


def test_commit_releases_the_held_previous_release(w):
    p2 = _done(w)
    p2.word("upd_commit", server_word("upd_commit", {"id": UPD_ID}))
    assert len(w.scene.updates.calls_of("commit")) == 1
    p2.halt()


def test_a_repeated_commit_is_a_second_chance_and_changes_nothing(w):
    """Повтор фиксации своим номером зовёт установщика ещё раз (первый раз он мог отказать), запись прежняя."""
    p2 = _done(w)
    p2.word("upd_commit", server_word("upd_commit", {"id": UPD_ID}))
    store = Store(w.st.kernel, clock=w.st.base.clock)
    before = store.cmd()
    p2.word("upd_commit", server_word("upd_commit", {"id": UPD_ID}))
    p2.word("upd_commit", server_word("upd_commit", {"id": UPD_ID2}))
    assert len(w.scene.updates.calls_of("commit")) == 2 and store.cmd() == before
    p2.halt()


def test_revert_brings_the_previous_release_back_and_answers_without_events(w):
    """Откат на месте заменяет процесс (как в 4.2.0): `upd_ack` отправляет новый процесс на прежней версии."""
    p2 = _done(w)
    p2.word("upd_revert", server_word("upd_revert", {"id": UPD_ID, "to": "v" + STAND}))
    assert len(w.scene.updates.calls_of("revert")) == 1
    assert p2.api.state().state == "reverting" and w.st.events.kinds() == []
    installed_as(w.mp, w.scene, STAND)
    p3 = restart(w.st, w.scene, p2)
    p3.part.opened(SERVER)
    assert p3.until(lambda: w.scene.acks(UPD_ID)[-1][1] == "reverted"), "откат не сказан серверу новым процессом"
    p3.halt()
    assert p3.api.state().state == "reverted"
    record = Store(w.st.kernel, clock=w.st.base.clock).cmd()
    assert (record["id"], record["state"], record["revert_to"]) == (UPD_ID, "reverted", "v" + STAND)
    assert w.scene.ack_bodies()[-1]["version"] == STAND
    assert w.st.events.kinds() == []


def test_a_commit_after_a_failed_revert_releases_what_was_left(w):
    """Откат не удался, парк дошёл до версии шлюза: фиксация номером той же команды снимает оставшееся, итог отката в
    записи прежний; чужой номер — ничего."""
    p2 = _done(w)
    w.scene.ready = False
    p2.word("upd_revert", server_word("upd_revert", {"id": UPD_ID, "to": "v" + STAND}))
    assert p2.api.state().state == "revert_failed"
    p2.word("upd_commit", server_word("upd_commit", {"id": UPD_ID2}))
    assert w.scene.updates.calls_of("commit") == []
    p2.word("upd_commit", server_word("upd_commit", {"id": UPD_ID}))
    assert len(w.scene.updates.calls_of("commit")) == 1
    record = Store(w.st.kernel, clock=w.st.base.clock).cmd()
    assert (record["state"], record["committed"]) == ("revert_failed", True)
    assert w.st.events.kinds() == []
    p2.halt()


def test_a_revert_with_nothing_to_return_to_is_revert_failed(w):
    p2 = _done(w)
    w.scene.revert_error = ApiError("failed", {"why": "no_prev"})
    p2.word("upd_revert", server_word("upd_revert", {"id": UPD_ID, "to": "v" + STAND}))
    assert w.scene.acks(UPD_ID)[-1][1:] == ("revert_failed", "revert")
    assert w.st.events.kinds() == []
    p2.halt()
