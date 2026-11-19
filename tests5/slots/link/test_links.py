"""Чтения линка слота (`links`, `link`, `link_state`): согласованное — из строки слота, живое — со слов `peers`;
«не узнать» живое — поля `None`, а не «лежит»; счётчики для улик о трафике — за вычетом канала.

Цена ошибки: карточка показывает «линк лежит», когда служба хоста просто не ответила, и администратор
перевыпускает рабочий шлюз; перечень линков падает целиком из-за одного неотвеченного чтения; маршрутизация
принимает отказ чтения счётчиков за «трафика нет» и уводит пользователей с живого шлюза; адреса сторон /30
перепутаны — файервол и пинг смотрят не на тот конец.
"""
from __future__ import annotations

import datetime as dt

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from .._make import FIRST_LINK, link_name, link_of, moment, sides, why
from ._make import hand_port, live, peers_fail


def _two(w):
    w.usable_slot(1)
    w.usable_slot(2)
    w.trail.clear()


# ── согласованное ────────────────────────────────────────────────────────────

def test_the_link_carries_the_agreed_values_of_the_slot_row(w):
    _two(w)
    for n in (1, 2):
        link, port, cidr = link_of(n)
        srv, gw = sides(cidr)
        got = w.slots.link(n)
        assert (got.slot, got.iface, got.port, got.cidr) == (n, link, port, cidr), f"линк слота {n} не из строки"
        assert (got.server_addr, got.gateway_addr) == (srv, gw), "адреса сторон /30 перепутаны"


def test_the_first_slot_is_on_the_base_link_and_the_others_on_numbered_ones(w):
    _two(w)
    assert [l.iface for l in w.slots.links()] == [FIRST_LINK, link_name(2)]
    assert w.slots.base_link() == FIRST_LINK


def test_the_links_follow_the_order_of_the_list(w):
    """Предпочтительный первым, затем по номеру — тот же порядок, что `list` (правило 1)."""
    w.usable_slot(1)
    w.usable_slot(2, preferred=True)
    assert [l.slot for l in w.slots.links()] == [s.id for s in w.slots.list()] == [2, 1]


def test_no_slots_means_no_links(w):
    assert w.slots.links() == []


def test_a_missing_slot_has_no_link(w):
    _two(w)
    with pytest.raises(ApiError) as e:
        w.slots.link(5)
    assert why(e) == ("failed", m.NO_SLOT)


def test_reading_the_link_does_not_touch_the_host_steps(w):
    """Чтение линка — без шагов скрипта и без пинга: карточку открывают часто."""
    _two(w)
    live(w, 1, handshake=w.clock.now())
    w.slots.links()
    w.slots.link(1)
    steps = [n for n in w.trail.names("core") if n.startswith("link.")]
    assert steps == [], f"чтение линка звало службу хоста: {steps}"


# ── живое ────────────────────────────────────────────────────────────────────

def test_the_live_part_comes_from_the_kernel_peer(w):
    _two(w)
    at = w.clock.now() - dt.timedelta(seconds=20)
    live(w, 1, handshake=at, endpoint="198.51.100.7:51820")
    got = w.slots.link(1)
    assert got.handshake_at == moment(at), "рукопожатие не со слов ядра"
    assert got.ext_ip == "198.51.100.7", "внешний адрес шлюза не из адреса пира"


def test_an_unread_kernel_peer_is_unknown_not_down(w):
    """`peers.show` отказал — `ok`, `handshake_at`, `ext_ip` равны `None`, отказа нет (не узнать ≠ лежит)."""
    _two(w)
    live(w, 1, handshake=w.clock.now())
    peers_fail(w, "show")
    got = w.slots.link(1)
    assert (got.ok, got.handshake_at, got.ext_ip) == (None, None, None), \
        f"отказ чтения превратился в факт: ok={got.ok}, handshake={got.handshake_at}"
    assert got.port == link_of(1)[1], "согласованное пропало вместе с живым"


def test_one_unread_peer_does_not_fail_the_list(w):
    _two(w)
    peers_fail(w, "show")
    got = w.slots.links()
    assert [l.slot for l in got] == [1, 2], "перечень линков отказал из-за одного чтения"
    assert all(l.ok is None for l in got)


def test_an_unread_head_leaves_the_live_port_unknown(w):
    _two(w)
    hand_port(w, 1, 8444)
    peers_fail(w, "heads")
    assert w.slots.link(1).port_live is None, "порт живого конфига «узнан» при отказе чтения"


def test_the_live_port_is_named_only_when_it_was_changed_by_hand(w):
    _two(w)
    assert w.slots.link(1).port_live is None, "порт живого конфига совпадает — его нечего называть"
    hand_port(w, 1, 8444)
    got = w.slots.link(1)
    assert got.port_live == 8444
    assert got.port == link_of(1)[1], "согласованный порт подхватил ручной"


# ── состояние для улик о трафике ─────────────────────────────────────────────

def test_the_link_state_is_the_kernel_handshake_and_counters(w):
    """Сессий канала нет — вычитать нечего: счётчики ядра как есть."""
    _two(w)
    at = w.clock.now() - dt.timedelta(seconds=5)
    live(w, 2, handshake=at, rx=1_000_000, tx=2_000_000)
    got = w.slots.link_state(2)
    assert got == m.LinkState(handshake=moment(at), rx=1_000_000, tx=2_000_000)


def test_the_link_state_of_a_link_without_handshake(w):
    _two(w)
    live(w, 1, handshake=None, rx=0, tx=0)
    assert w.slots.link_state(1).handshake is None


def test_the_link_state_is_refused_when_it_cannot_be_read(w):
    """Маршрутизация судит по счётчикам о живости: «не прочитано» обязано прийти отказом, а не нулями."""
    _two(w)
    live(w, 1, handshake=w.clock.now(), rx=10, tx=10)
    peers_fail(w, "show")
    e = refused(w.slots.link_state, 1)
    assert e.name == "unavailable", f"отказ чтения пришёл как {e.name}"


def test_the_link_state_of_a_missing_slot(w):
    _two(w)
    with pytest.raises(ApiError) as e:
        w.slots.link_state(7)
    assert why(e) == ("failed", m.NO_SLOT)


# ── слот чужой линии ─────────────────────────────────────────────────────────

def test_a_slot_of_another_line_keeps_its_link(w):
    """«Голая карточка» держит линк: по нему шлюз придёт снова после обновления (II.12)."""
    w.usable_slot(1)
    w.transfer_slot(2)
    live(w, 2, handshake=w.clock.now())
    assert [l.slot for l in w.slots.links()] == [1, 2]
    got = w.slots.link(2)
    assert (got.iface, got.port) == link_of(2)[:2]
    assert got.handshake_at == moment(w.clock.now())
