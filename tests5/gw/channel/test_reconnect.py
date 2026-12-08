"""Переподключение без паузы: операция `reconnect` (линк встал на новые ключи — фиксация ждёт новой сессии) и такт
`watch`, заметивший новый порт канала в юните обвязки.

Цена ошибки: шлюз, подключённый снова командой после долгого отсутствия конфига линка, молчит до такта `watch`
(клиент погашен, а `reconnect` его не поднимает); после смены ключей шлюз сидит в старой сессии или ждёт паузу переподключения — сервер не получает
приветствия новым ключом и через срок переключения возвращается на прежние ключи; `reconnect` снимает остановку
подключений — шлюз, которому сервер отказал в сопряжении, снова стучится; после смены порта документом шлюз
остаётся на прежнем порту, пока сервер его слушает, а потом теряет канал.
"""
from __future__ import annotations

from awgbot.agent.gw.channel import api
from awgbot.agent.gw.channel.model import LINK_GONE_S, SESSION_PAUSES_S
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.proto.errors import ApiError

from ._make import CONF, wait


def test_reconnect_is_an_in_process_act_of_the_contract():
    assert "reconnect" in api.SERVED["gateway"]


def test_reconnect_closes_the_session_and_dials_again_without_the_pause(ch):
    srv = ch.open()
    asked = ch.waiter.count()
    assert ch.api.reconnect() is None
    assert srv.peer.wait_closed(), "живая сессия пережила переподключение"
    assert ch.net.wait_dials(2), "новой попытки нет без сдвига часов — шлюз ждёт паузу"
    assert ch.waiter.count() == asked, f"перед новой попыткой была пауза: {ch.waiter.asked[asked:]}"
    ch.open()
    assert ch.api.state().online


def test_reconnect_in_the_pause_dials_at_once(ch):
    ch.net.refuse(1)
    ch.run()
    assert ch.net.wait_dials(1)
    assert ch.waiter.wait_asked(1), "шлюз не встал в паузу после отказа"
    ch.api.reconnect()
    assert ch.net.wait_dials(2), "переподключение ждёт конца паузы"
    ch.open()


def test_reconnect_keeps_a_held_channel_held(ch):
    """Остановленный после отказа в сопряжении канал не стучится и после `reconnect`."""
    ch.open()
    ch.api.hold(True)
    assert wait(lambda: not ch.api.state().online)
    n = ch.net.count()
    ch.api.reconnect()
    for _ in range(3):
        ch.advance(SESSION_PAUSES_S[-1] * 1.5)
    assert ch.net.count() == n, "переподключение сняло остановку подключений"
    assert ch.api.state().online is False
    ch.api.hold(False)
    assert ch.net.wait_dials(n + 1), "разрешённый канал не подключился"
    ch.open()


def test_the_watch_redials_on_the_new_port_of_the_plumbing_unit(ch):
    ch.scene.port = 8799
    srv = ch.open()
    assert srv.peer.port == 8799
    ch.scene.port = 8800
    ch.st.tick("gw.channel.watch")
    assert srv.peer.wait_closed(), "сессия на прежнем порту пережила смену порта"
    assert ch.net.wait_dials(2), "новой попытки на новый порт нет без паузы"
    assert ch.net.dials[1][1] == 8800, ch.net.dials
    ch.open()


def test_the_watch_counts_an_unnamed_port_as_the_default_one(ch):
    ch.scene.port = None
    srv = ch.open()
    ch.scene.port = wlink.DEFAULT_PORT
    ch.st.tick("gw.channel.watch")
    ch.mark()
    assert not srv.peer.closed and ch.net.count() == 1, "тот же порт — а сессия переподключена"


def test_the_watch_leaves_the_session_on_the_same_port(ch):
    ch.scene.port = 8799
    srv = ch.open()
    for _ in range(3):
        ch.st.tick("gw.channel.watch")
    ch.mark()
    assert not srv.peer.closed and ch.net.count() == 1


def test_the_watch_leaves_a_session_on_the_port_of_a_part(ch):
    """Сессия сопряжения идёт на порт из токена: порт юнита (прежнего сервера) её не меряет."""
    ch.scene.part("gw.join", ["join_eph"], port=9123)
    srv = ch.open()
    assert srv.peer.port == 9123
    ch.scene.port = 8800
    ch.st.tick("gw.channel.watch")
    ch.mark()
    assert not srv.peer.closed and ch.net.count() == 1


def test_an_unread_unit_does_not_move_the_session(ch):
    """«Не узнать» ≠ «другой порт»: юнит не прочитан — сессия стоит."""
    ch.scene.port = 8799
    srv = ch.open()
    ch.scene.host.reset("env").raises("env", ApiError("unavailable", {"via": "core", "why": "connect"}))
    ch.st.tick("gw.channel.watch")
    ch.mark()
    assert not srv.peer.closed and ch.net.count() == 1


def _retire(ch):
    """Конфиг линка пропал дольше `LINK_GONE_S` — такт `watch` гасит клиента; затем конфиг снова есть, но такт
    `watch` ещё не ходил."""
    srv = ch.open()
    ch.scene.conf = None
    ch.st.tick("gw.channel.watch")
    ch.advance(LINK_GONE_S + 1)
    ch.st.tick("gw.channel.watch")
    assert srv.peer.wait_closed() and wait(lambda: not ch.api.state().online), "клиент не погашен"
    for _ in range(2):
        ch.advance(SESSION_PAUSES_S[-1] * 1.5)
    n = ch.net.count()
    assert n == 1, "погашенный клиент стучится"
    ch.scene.conf = CONF
    return n


def test_reconnect_raises_a_retired_client_without_the_watch(ch):
    """Новая команда подключения поставила линк: попытка — сразу, не дожидаясь такта `watch`."""
    n = _retire(ch)
    ch.api.reconnect()
    assert ch.net.wait_dials(n + 1), "погашенный клиент ждёт такта watch после reconnect"
    ch.open()
    assert ch.api.state().online


def test_reconnect_keeps_a_held_and_retired_channel_held(ch):
    n = _retire(ch)
    ch.api.hold(True)
    ch.api.reconnect()
    for _ in range(3):
        ch.advance(SESSION_PAUSES_S[-1] * 1.5)
    assert ch.net.count() == n, "reconnect снял остановку подключений"
    ch.api.hold(False)
    assert ch.net.wait_dials(n + 1), "разрешённый канал не подключился"
