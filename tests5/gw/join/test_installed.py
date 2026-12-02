"""Отметки установки: «установлен» серверу — раз и только в первый час после первого запуска; открытие сессии
`gw.host` не спрашивает (пометки устройства шлюзом нет).

Цена ошибки: давно работающий шлюз после рестарта объявляется «новым» администратору сервера; «установлен» каждой
сессией.
"""
from __future__ import annotations

from awgbot.agent.gw.join import model as join_model
from awgbot.agent.wire.gwchan import kinds

from ._make import SERVER, restart


def test_the_first_start_on_a_fresh_base_is_marked_once(w):
    w.p.start()
    first = w.p.api.first_start()
    assert first == w.st.clock.moment(), "первый запуск на свежей базе не отмечен"
    w.st.clock.shift(seconds=300)
    p2 = restart(w.st, w.scene)
    p2.start()
    assert p2.api.first_start() == first, "повторный запуск сдвинул отметку — каждый рестарт открывал бы новый час"


def test_installed_goes_once_within_the_first_hour(w):
    w.p.start()
    w.st.clock.shift(seconds=600)
    w.p.part.opened(SERVER)
    assert w.scene.said("installed") == [{}], "«установлен» не ушёл в первой сессии первого часа"
    w.p.part.opened(SERVER)
    p2 = restart(w.st, w.scene)
    p2.part.opened(SERVER)
    assert len(w.scene.said("installed")) == 1, "«установлен» ушёл не один раз"


def test_installed_is_not_said_after_the_first_hour(w):
    w.p.start()
    w.st.clock.shift(seconds=join_model.INSTALLED_WINDOW_S + 60)
    w.p.part.opened(SERVER)
    assert w.scene.said("installed") == [], "«шлюз настроен» спустя часы только пугает"


def test_installed_is_not_said_without_the_first_start_mark(w):
    w.p.part.opened(SERVER)
    assert w.p.api.first_start() is None and w.scene.said("installed") == []


def test_opening_a_session_asks_the_host_nothing_and_says_no_mark(w):
    before = len(w.scene.gwhost.calls)
    w.p.part.opened(SERVER)
    assert w.scene.gwhost.calls[before:] == [], "открытие сессии спросило службу шлюза"
    assert "claim" not in kinds.WORDS and w.scene.said("claim") == []
