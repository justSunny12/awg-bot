"""Куда стучится канал сразу после смены линка и как такт наблюдения узнаёт, есть ли конфиг линка.

Адрес сервера — парный в /30 своего адреса из `[Interface] Address` стоящего конфига линка (его и так читают ради
ключа подписи), а не из фактов такта монитора: те отстают на минуты.

Цена ошибки: на свежем шлюзе после команды подключения попыток нет до такта монитора — код подтверждения в терминале
появляется через минуты; после подключения к другому серверу попытки уходят по адресу прежнего /30. Такт наблюдения,
читающий секретный конфиг ради «есть ли он», гоняет ключи линка по проводу агент ↔ служба хоста на каждом коммите
`gw.host`; «не прочитан» не должно гасить клиента.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.gw.host.model import ConfSeen
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.proto.errors import ApiError

from ._make import PRIV, wait

PEER_PUB = base64.b64encode(b"\x33" * 32).decode()


def _conf(address: str | None) -> str:
    addr = f"Address = {address}\n" if address is not None else ""
    return (f"[Interface]\nPrivateKey = {PRIV}\n{addr}\n[Peer]\nPublicKey = {PEER_PUB}\n"
            f"Endpoint = 203.0.113.20:51820\nPersistentKeepalive = 25\n")


def test_after_a_join_the_first_attempt_goes_to_the_address_of_the_new_conf_without_a_monitor_tick(ch):
    """Свежий шлюз: такта монитора ещё не было (`link().addr` пуст), конфиг линка уже стоит."""
    ch.scene.addr = None
    ch.scene.conf = _conf("10.77.0.2/30")
    ch.accept()
    srv, _gw = wlink.link_hosts("10.77.0.0/30")
    assert ch.net.dials[0][0] == srv, ch.net.dials


def test_a_conf_of_another_30_takes_the_attempt_to_the_new_server_address(ch):
    """Подключили к другому серверу: факты такта ещё о прежнем /30, конфиг — уже новый."""
    ch.scene.addr = "10.99.0.2/30"
    ch.scene.conf = _conf("10.55.0.6/30")
    ch.accept()
    srv, _gw = wlink.link_hosts("10.55.0.4/30")
    assert ch.net.dials[0][0] == srv, ch.net.dials
    assert ch.net.dials[0][0] != wlink.link_hosts("10.99.0.0/30")[0]


def test_the_server_address_is_the_other_host_of_the_30_whichever_side_the_gateway_holds(ch):
    srv, gw = wlink.link_hosts("10.66.0.0/30")
    ch.scene.addr = None
    ch.scene.conf = _conf(f"{srv}/30")                    # шлюз держит «серверный» адрес — парный всё равно другой
    ch.accept()
    assert ch.net.dials[0][0] == gw, ch.net.dials


def test_a_conf_without_an_address_falls_back_to_the_last_tick(ch):
    ch.scene.addr = "10.44.0.2/30"
    ch.scene.conf = _conf(None)
    ch.accept()
    assert ch.net.dials[0][0] == wlink.link_hosts("10.44.0.0/30")[0], ch.net.dials


def test_no_address_anywhere_means_no_attempt(ch):
    ch.scene.addr = None
    ch.scene.conf = _conf(None)
    ch.run()
    assert ch.waiter.wait_asked(1), "шлюз не встал в паузу без адреса"
    assert ch.net.count() == 0, ch.net.dials


# ── такт наблюдения: есть ли конфиг — по несекретным фактам обхода ───────────

def test_the_watch_tick_does_not_read_the_secret_link_conf(ch):
    ch.open()
    before = len(ch.scene.host.calls_of("link_conf"))
    for _ in range(5):
        ch.st.commit_of("gw.host")
        ch.st.sched.run_woken()
        ch.st.tick("gw.channel.watch")
    assert len(ch.scene.host.calls_of("link_conf")) == before, "такт наблюдения читает секретный конфиг линка"
    assert ch.scene.host.calls_of("conf_seen"), "такт наблюдения не смотрел факты обхода"


def test_an_unread_conf_in_the_last_walk_never_retires_the_client(ch):
    """«Не узнать ≠ нет»: обход не прочитал конфиг линка — счёт «конфига нет» не начинается."""
    srv = ch.open()
    ch.scene.conf_read = False
    for _ in range(4):
        ch.st.tick("gw.channel.watch")
        ch.advance(400)
        _talk(srv)
    ch.st.tick("gw.channel.watch")
    ch.mark()
    assert not srv.peer.closed and ch.api.state().online


def test_an_unread_walk_does_not_reset_the_gone_count(ch):
    srv = ch.open()
    ch.scene.conf = None
    ch.st.tick("gw.channel.watch")                       # «нет» — счёт пошёл
    ch.advance(300)
    _talk(srv)                                           # сессию закрывает счёт «конфига нет», а не проба
    ch.scene.conf_read = False
    ch.st.tick("gw.channel.watch")                       # не прочитан — счёт стоит, но не сброшен
    ch.scene.conf_read = True
    ch.advance(301)
    _talk(srv)
    ch.st.tick("gw.channel.watch")
    assert srv.peer.wait_closed(), "непрочитанный обход сбросил счёт «конфига нет»"


def test_an_unread_walk_summary_leaves_the_session(ch):
    srv = ch.open()
    ch.scene.host.reset("conf_seen").raises("conf_seen", ApiError("unavailable", {"via": "core", "why": "connect"}))
    ch.scene.conf = None
    for _ in range(3):
        ch.st.tick("gw.channel.watch")
        ch.advance(700)
        _talk(srv)
    ch.mark()
    assert not srv.peer.closed and wait(lambda: ch.api.state().online)


def _talk(srv) -> None:
    """Сервер сказал слово (и шлюз его разобрал): тишина не копится, проба жизни сервера сессию не трогает."""
    srv.role_again()
    assert srv.peer.wait_idle()


@pytest.mark.parametrize("contract, print_", [("", None), (None, "")], ids=["no_print", "no_stamp"])
def test_a_half_read_conf_never_retires_the_client(ch, contract, print_):
    """Штампа нет, а отпечаток не узнан (его сняла транзакция) — это не «конфига нет»: сессия живёт."""
    srv = ch.open()
    ch.scene.host.reset("conf_seen").answer_with("conf_seen", lambda: ConfSeen(
        contract=contract, link_print=print_, channel_port=ch.scene.port, port_read=True))
    for _ in range(4):
        ch.st.tick("gw.channel.watch")
        ch.advance(400)
        _talk(srv)
    ch.st.tick("gw.channel.watch")
    ch.mark()
    assert not srv.peer.closed and ch.api.state().online
