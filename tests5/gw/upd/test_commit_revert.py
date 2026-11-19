"""Фиксация и откат набора по командам сервера: `upd_commit` снимает удержание прежнего, `upd_revert` возвращает
прежний выпуск (снимок 5.x); откат, которому не на что вернуться, — `revert_failed`.

Цена ошибки: удержание прежнего не снято — каталог прежнего выпуска лежит на шлюзе вечно; откат набора «прошёл», а
шлюз на новой версии — набор считает парк согласованным; администратор не узнаёт, что шлюз вернулся.
"""
from __future__ import annotations

from awgbot.proto.errors import ApiError

from ._make import REVERTED, SERVER, STAND, TARGET_V, UPD_ID, applied, bare, installed_as, restart, server_word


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


def test_revert_brings_the_previous_release_back_and_says_so(w):
    """Откат на месте заменяет процесс (как в 4.2.0): «вернулся» говорит новый процесс на прежней версии."""
    p2 = _done(w)
    p2.word("upd_revert", server_word("upd_revert", {"id": UPD_ID, "to": "v" + STAND}))
    assert len(w.scene.updates.calls_of("revert")) == 1
    assert p2.api.state().state == "reverting" and w.st.events.of(REVERTED) == []
    installed_as(w.mp, w.scene, STAND)
    p3 = restart(w.st, w.scene, p2)
    p3.part.opened(SERVER)
    assert p3.until(lambda: w.scene.acks(UPD_ID)[-1][1] == "reverted"), "откат не сказан серверу новым процессом"
    ev = w.st.events.of(REVERTED)
    assert len(ev) == 1 and bare(str(ev[0].fields["prev"])) == STAND
    p3.halt()


def test_a_revert_with_nothing_to_return_to_is_revert_failed(w):
    p2 = _done(w)
    w.scene.revert_error = ApiError("failed", {"why": "no_prev"})
    p2.word("upd_revert", server_word("upd_revert", {"id": UPD_ID, "to": "v" + STAND}))
    assert w.scene.acks(UPD_ID)[-1][1:] == ("revert_failed", "revert")
    assert w.st.events.of(REVERTED) == []
    p2.halt()
