"""Сторона хоста канала и факты для верхних (долгая задача `slots.channel`; `fw_links`,
`channel_ports`, `old_uplink`): слушатель — только на адресах линков, по серверу на адрес, сокет процесс агента
открывает сам (у службы хоста он не просит ничего); лежащий линк одного слота не уносит канал другого; слот —
пара «адрес + ключ»; файерволу — линки, порты и транзит.

Цена ошибки: слушатель на всех адресах сервера открывает канал наружу; один непригодный адрес линка (линк ещё не
поднят) оставляет без канала все шлюзы; шлюз с ключом соседнего слота получает сессию чужого слота и его
документ; файервол не открывает порт канала или пускает транзит через слот, который шлюзом не работает.

Тесты самого слушателя и его адресов идут на настоящих TCP-сокетах (`make(tcp=True)`), прочие — транспортом в
памяти общего стенда.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from tests5.slots._make import link_name

from ._make import again, alive_word, fault, listen_addrs, listening, need_loop, until


# ── слушатель ────────────────────────────────────────────────────────────────

def test_the_listener_stands_on_the_link_address_and_the_channel_port(make):
    w = make(tcp=True)
    w.usable_slot(1)
    w.listen()
    assert listening(w.server_addr(1), w.port)
    bound = listen_addrs(w.port)
    if bound is not None:                               # Linux: видно, на каких адресах стоит порт
        assert bound == {w.server_addr(1)}, f"слушатель канала не только на адресе линка: {bound}"


def test_the_listener_asks_the_host_service_for_nothing(make):
    """Сокет слушателя на адресе своего линка процесс агента открывает сам (`core/net` такого назначения нет)."""
    w = make(tcp=True)
    w.usable_slot(1)
    w.listen()
    w.session(1)
    asked = [op for op in w.host.ops() if op.startswith("net.")]
    assert asked == [], f"слушатель канала просил сокет у службы хоста: {asked}"


def test_a_bare_card_slot_keeps_its_listener(make):
    """Шлюз чужой линии должен прийти снова после обновления: слушатель на его линке остаётся."""
    w = make(tcp=True)
    w.transfer_slot(1)
    w.listen(1)
    assert listening(w.server_addr(1), w.port)


def test_a_link_address_that_is_not_up_does_not_take_the_other_slot_down(make):
    """Адрес линка слота 2 на машине не поднят (bind откажет): слот 1 слушает и держит сессию, задача жива."""
    w = make(cidrs={2: "192.0.2.0/30"})
    gw = w.usable_slot(1)
    w.usable_slot(2)
    lst = w.listen(1)
    conn, _ = w.session(1)
    assert alive_word(w, conn, gw), "сессия слота 1 не принимает слов"
    assert lst.error is None and lst.thread.is_alive(), f"задача слушателя упала: {lst.error!r}"


def test_two_slots_hold_their_sessions_at_once(make):
    w = make(tcp=True)
    need_loop("127.0.0.5")
    w.usable_slot(1)
    w.usable_slot(2)
    w.listen()
    w.session(1)
    w.session(2)
    assert (w.slots.channel_alive(1), w.slots.channel_alive(2)) == (True, True)
    bound = listen_addrs(w.port)
    if bound is not None:
        assert bound == {w.server_addr(1), w.server_addr(2)}, f"по слушателю на адрес линка: {bound}"


def test_the_key_of_another_slot_opens_no_session_at_this_address(w):
    """Шлюз слота 2 (его адрес и ключ) на адресе сервера слота 1 — не сессия: слот узнаётся по паре адресов."""
    w.usable_slot(1)
    w.usable_slot(2)
    w.listen()
    conn = w.connect(1, w.gws[2])
    conn.hello()
    assert conn.rest() == b"", "шлюз со ключом соседнего слота получил ответ"
    assert until(lambda: fault(w, 2) == "wrong_slot"), fault(w, 2)
    assert fault(w, 1) is None, "отказ записан слоту, чей адрес слушали, а не подключившемуся"
    assert (w.slots.channel_alive(1), w.slots.channel_alive(2)) == (False, False)


def test_a_gateway_in_touch_gets_no_fault_for_a_stray_connection(w):
    """Живой сессии чужой адрес не помеха: отказ всплыл бы причиной, когда связь прервётся совсем по другой."""
    w.usable_slot(1)
    gw = w.usable_slot(2)
    w.listen()
    held, _ = w.session(2)
    conn = w.connect(1, again(gw))
    conn.hello()
    assert conn.rest() == b"" and conn.closed()
    assert alive_word(w, held, gw)
    assert (fault(w, 1), fault(w, 2)) == (None, None)


def test_a_slot_added_later_gets_its_listener(w, monkeypatch):
    """Слушатели подхватывают новый слот тактом живости (как в 4.2.0): строку стенд кладёт, не будя слушатель."""
    w.usable_slot(1)
    w.listen(1)
    monkeypatch.setattr(w, "_relisten", lambda: None)
    w.usable_slot(2)
    assert not w.is_listening(2)
    w.tick("slots.liveness")
    assert until(lambda: w.is_listening(2)), "у нового слота не встал слушатель"
    w.session(2)


def test_a_slot_is_recognised_by_the_pair_of_addresses_not_by_one_of_them(w):
    """Ключ слота верный, адрес сервера — его, а адрес шлюза ничей: не сессия, ни байта, отказа — никому."""
    w.usable_slot(1)
    w.listen()
    conn = w.connect(1, peer="127.0.0.9")
    conn.hello()
    assert conn.rest() == b"", "соединение с чужого адреса шлюза получило ответ"
    assert conn.closed() and fault(w, 1) is None, "чужое соединение записано отказом слоту, чей адрес слушали"
    assert w.slots.channel_alive(1) is False
    w.session(1)                                       # с адреса шлюза своего слота — сессия


def test_removing_a_slot_closes_only_its_listener_and_session(w):
    gw1 = w.usable_slot(1)
    w.usable_slot(2)
    w.live(1)                                  # линк слота 1 жив: такт живости снимает сессии мёртвых линков
    w.listen()
    first, _ = w.session(1)
    second, _ = w.session(2)
    with w.admin_acts():
        w.slots.remove(2)
    w.tick("slots.liveness")
    assert second.closed(), "сессия снятого слота жива"
    assert until(lambda: not w.is_listening(2)), "слушатель снятого слота остался"
    assert alive_word(w, first, gw1), "снятие соседнего слота задело сессию"


# ── порт канала ──────────────────────────────────────────────────────────────

def test_the_channel_port_is_the_setting(w):
    w.usable_slot(1)
    assert w.slots.channel_ports() == m.ChannelPorts(port=w.port, extra=[])


def test_no_channel_port_while_the_slots_are_not_set_up(make):
    w = make(settings={"app.routing.gw_interface": ""})
    assert w.slots.channel_ports().port is None


# ── линки для файервола ──────────────────────────────────────────────────────

def test_the_link_of_a_usable_slot_for_the_firewall(w):
    w.usable_slot(1)
    facts = {f.link: f for f in w.slots.fw_links()}
    port = int(m.LINK_PORTS.default[0])                 # порт линка первого слота — первый из настройки
    assert facts[link_name(1)] == m.LinkFact(link=link_name(1), port=port, gw4=w.gw_addr(1), vps4=w.server_addr(1),
                                             quarantined=False, transit=False)


def test_the_transit_follows_the_lan_mode_of_a_usable_slot(w):
    w.usable_slot(1, lan=["192.168.60.0/24"], lan_mode=True)
    w.usable_slot(2)
    facts = {f.link: f.transit for f in w.slots.fw_links()}
    assert facts == {link_name(1): True, link_name(2): False}


def test_an_unread_link_config_gives_empty_fields_not_a_refusal(w):
    w.usable_slot(1)
    w.low.peers.reset("heads").refuse("heads", "unavailable", {"via": "core", "op": "iface.heads", "code": "failed",
                                                               "why": "read", "detail": "DUMMY"})
    try:
        facts = {f.link: f for f in w.slots.fw_links()}
    except ApiError as e:                                # pragma: no cover — провал с понятной причиной
        pytest.fail(f"fw_links отказал вместо пустых полей: {e!r}")
    fact = facts[link_name(1)]
    assert (fact.port, fact.gw4, fact.vps4) == (None, None, None), fact


# ── переезд профилей ─────────────────────────────────────────────────────────

def test_no_old_uplink_without_a_moving_interface(w):
    """Окна переезда нет (`peers.ifaces` — только основной интерфейс): ждать аплинка нового интерфейса некому."""
    w.usable_slot(1)
    w.transfer_slot(2)
    assert w.slots.old_uplink() == []
