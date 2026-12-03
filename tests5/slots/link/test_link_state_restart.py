"""Счётчики линка для улик трафика (`link_state`) после переподъёма линка: счётчики ядра начинаются с нуля, счёт
байт канала процесса — нет; прирост между замерами — трафик пользователей, и после переподъёма тоже.

Цена ошибки: агент неделю на связи, каналом слота прошли мегабайты; после смены ключей улики «обратный трафик есть»
у маршрутизации нулевые, пока трафик пользователей не перекроет весь канал за жизнь процесса, — слот, который
несёт трафик, выглядит молчащим.
"""
from __future__ import annotations

from awgbot.agent.slots.live import MSG_OVERHEAD

BIG = 20_000_000


def _live(w):
    return w.built.api._ctx.live


def _state(w):
    got = w.slots.link_state(1)
    return int(got.rx), int(got.tx)


def test_after_the_kernel_counters_restart_user_traffic_shows_at_once(w):
    w.usable_slot(1)
    _live(w).channel_add(1, rx=BIG, tx=BIG)
    w.live(1, rx=30_000_000, tx=30_000_000)
    rx0, tx0 = _state(w)
    assert rx0 > 0 and tx0 > 0
    w.live(1, rx=1_000, tx=1_000)                       # линк переподнят: счётчики ядра с нуля
    assert _state(w) == (0, 0)
    w.live(1, rx=1_000 + 5_000_000, tx=1_000 + 3_000_000)
    assert _state(w) == (5_000_000, 3_000_000), "трафик после переподъёма спрятан за счётом канала"


def test_after_the_restart_the_channel_is_still_left_out_of_the_growth(w):
    w.usable_slot(1)
    live = _live(w)
    live.channel_add(1, rx=BIG, tx=BIG)
    w.live(1, rx=1_000, tx=1_000)
    before = _state(w)
    live.channel_add(1, rx=4_000, tx=0)
    w.live(1, rx=1_000 + 4_000 + MSG_OVERHEAD + 700, tx=1_000 + MSG_OVERHEAD)
    rx, tx = _state(w)
    assert (rx - before[0], tx - before[1]) == (700, 0), "байты канала засчитаны трафиком пользователей"


def test_the_counters_never_go_below_zero_while_the_channel_outgrows_the_kernel(w):
    w.usable_slot(1)
    live = _live(w)
    w.live(1, rx=10_000, tx=10_000)
    for _ in range(3):
        live.channel_add(1, rx=50_000, tx=50_000)
        rx, tx = _state(w)
        assert rx >= 0 and tx >= 0


def test_a_removed_slot_takes_its_shift_away(w):
    w.usable_slot(1)
    live = _live(w)
    live.channel_add(1, rx=BIG, tx=BIG)
    w.live(1, rx=1_000, tx=1_000)
    assert _state(w) == (0, 0)
    live.forget(1)                                      # слот снят, номер снова занят
    w.live(1, rx=9_000, tx=8_000)
    assert _state(w) == (9_000, 8_000), "сдвиг прежнего слота достался новому"
