"""Счётчики линка для улик трафика (`link_state`): сырые счётчики ядра и порознь счёт байт канала процесса; пира
нет — счётчиков нет.

Цена ошибки: разность «ядро минус канал» вместо сырых падает с каждым служебным словом канала в простое, и
маршрутизация считает каждый такт перезапуском линка — зонд наружу каждый такт вместо редкого; нули вместо «пира
нет» — следующий пир с накопленными счётчиками выглядит приростом трафика, и слот признан живым без зонда.
"""
from __future__ import annotations

from .._make import link_name
from ._make import live

BIG = 20_000_000


def _live(w):
    return w.built.api._ctx.live


def _state(w):
    got = w.slots.link_state(1)
    return got.rx, got.tx, got.channel_rx, got.channel_tx


def test_the_counters_of_the_kernel_come_raw_and_the_channel_beside_them(w):
    w.usable_slot(1)
    _live(w).channel_add(1, rx=4_000, tx=1_000)
    live(w, 1, rx=30_000, tx=20_000)
    rx, tx, ch_rx, ch_tx = _state(w)
    assert (rx, tx) == (30_000, 20_000), "счётчики ядра отданы за вычетом канала"
    assert (ch_rx, ch_tx) == _live(w).channel_bytes(1) and ch_rx > 4_000 and ch_tx > 1_000


def test_a_restart_of_the_link_shows_as_falling_raw_counters(w):
    """Переподъём обнуляет ядро, а не счёт канала: сырые падают, канал остаётся — по сырым видно перезапуск."""
    w.usable_slot(1)
    _live(w).channel_add(1, rx=BIG, tx=BIG)
    live(w, 1, rx=30_000_000, tx=30_000_000)
    before = _state(w)
    live(w, 1, rx=1_000, tx=1_000)
    after = _state(w)
    assert (after[0], after[1]) == (1_000, 1_000)
    assert after[2:] == before[2:], "счёт канала сброшен переподъёмом ядра"


def test_channel_words_in_the_quiet_never_lower_the_raw_counters(w):
    """Простой: каждое слово канала растит его счёт с накладными сверх настоящих байт — сырые не падают."""
    w.usable_slot(1)
    seen = []
    kernel = 10_000
    for _ in range(5):
        _live(w).channel_add(1, rx=300, tx=0)
        kernel += 300 + 110
        live(w, 1, rx=kernel, tx=kernel)
        seen.append(_state(w)[0])
    assert seen == sorted(seen) and len(set(seen)) == 5


def test_no_peer_is_no_counters_not_zeros(w):
    w.usable_slot(1)
    w.low.live[link_name(1)] = []
    rx, tx, _, _ = _state(w)
    assert (rx, tx) == (None, None), "линк без пира отдал нули — следующий пир сойдёт за прирост"


def test_a_removed_slot_takes_its_channel_count_away(w):
    w.usable_slot(1)
    mem = _live(w)
    mem.channel_add(1, rx=BIG, tx=BIG)
    mem.forget(1)                                       # слот снят, номер снова занят
    live(w, 1, rx=9_000, tx=8_000)
    assert _state(w) == (9_000, 8_000, 0, 0), "счёт канала прежнего слота достался новому"
