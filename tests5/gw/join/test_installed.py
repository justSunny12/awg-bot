"""Отметки установки: «установлен» серверу — раз и только в первый час после первого запуска; пометка устройства
(`claim`) — в каждой новой сессии, пока она нужна.

Цена ошибки: давно работающий шлюз после рестарта объявляется «новым» администратору сервера; «установлен» каждой
сессией; шлюз, чью пометку сервер сбросил (`foreign`, `unconfirmed`), не повторяет `claim` — слот ждёт аплинка
вечно.
"""
from __future__ import annotations

from awgbot.agent.gw.join import model as join_model

from ._make import SERVER, claim_token, restart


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


def test_the_claim_goes_when_the_host_has_one_and_again_in_the_next_session(w):
    w.scene.claim = claim_token(w.st.clock)
    w.p.part.opened(SERVER)
    assert w.scene.said("claim") == [{"token": w.scene.claim}]
    w.p.part.closed()
    w.scene.claim = claim_token(w.st.clock)
    w.p.part.opened(SERVER)
    assert len(w.scene.said("claim")) == 2, "пометка устройства не повторена в новой сессии"


def test_no_claim_when_the_device_is_marked(w):
    w.scene.claim = None
    w.p.part.opened(SERVER)
    assert w.scene.said("claim") == []
