"""Повтор `link_go` тем же номером: переход уже исполняется — шлюз молчит и запись не трогает.

Цена ошибки: отказ `declined{unknown}` на повтор того же номера заставил бы сервер вернуть прежние ключи посреди
исполняемого переключения — линк рвётся на обеих сторонах.
"""
from __future__ import annotations

from awgbot.agent.gw.rekey import model as rekey_model

from ._make import RID, asked_and_ready, server_word, switched


def _go(w, rid=RID):
    w.p.word("link_go", server_word("link_go", {"id": rid}))


def _repeat_is_silent(w):
    acks, switches, before = len(w.scene.acks()), len(w.scene.switches), w.p.api.state()
    _go(w)
    assert w.scene.acks()[acks:] == [], "на повтор того же номера ушёл ответ"
    assert len(w.scene.switches) == switches, "повтор поставил конфиг ещё раз"
    assert w.p.api.state() == before, "повтор тронул запись перехода"


def test_a_repeat_after_the_switch_is_silent(w):
    switched(w.st, w.p)
    assert w.p.api.state().phase == "switched"
    _repeat_is_silent(w)


def test_a_repeat_while_the_new_config_still_waits_for_the_host_is_silent(w):
    asked_and_ready(w.p)
    w.scene.outcomes = ["busy", "busy"]
    _go(w)
    assert w.p.api.state().phase == "switched" and len(w.scene.switches) == 1
    _repeat_is_silent(w)


def test_a_repeat_after_going_back_is_silent(w):
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert w.p.api.state().phase == "back"
    _repeat_is_silent(w)


def test_another_number_while_switched_is_declined_unknown(w):
    switched(w.st, w.p)
    before = w.p.api.state()
    _go(w, "ffffffffffff")
    assert w.scene.acks("ffffffffffff")[-1][1:] == ("declined", "unknown")
    assert w.p.api.state() == before
