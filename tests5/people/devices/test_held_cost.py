"""Переданные (`held`, `lent`) и устройства без профиля (`unassigned`) — те же карточки, что `get`, и в окне
переезда; стороны переданных читаются раз на профиль, а не на устройство.

Цена ошибки: держатель с тридцатью устройствами одного владельца стоит главной тридцать чтений профиля с
привязками; в окне переезда список переданного показал бы не ту запись пары, что карточка.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.proto.types import Addr4, WgKey, WgPriv

from ..sqlcount import traced
from ..users._make import PSK
from ._make import MAIN

OWNER, HOLDER = 700, 800


def _lent(w, p, n: int, start: int = 0) -> list[int]:
    out = []
    for i in range(start, start + n):
        d = w.dev(p, f"D{i}")
        w.hand(d, OWNER, HOLDER)
        out.append(d)
    return out


def _holder(w, device: int) -> int:
    return int(w.devices.get(device).holder)


@pytest.mark.parametrize("show_new", [False, True])
def test_held_lent_and_unassigned_are_the_cards(w, show_new):
    p = w.user(OWNER, limit=0)
    before = _lent(w, p, 1)                              # до окна: пары нет
    w.wires.window()
    w.window.open(show_new=show_new)
    inside = _lent(w, p, 2, 1)                           # в окне: пара переезда
    pub = WgKey(base64.b64encode(b"\xab" * 32).decode())
    w.devices.quarantine(pub, WgPriv(PSK), Addr4("192.0.2.200"), MAIN)
    h = _holder(w, before[0])
    held = [x.device for x in w.devices.held(h)]
    lent = [x.device for x in w.devices.lent(p)]
    free = w.devices.unassigned()
    assert len(held) == len(lent) == 3 and len(free) == 1
    assert held == [w.devices.get(d.id) for d in held], "held расходится с карточкой"
    assert lent == [w.devices.get(d.id) for d in lent], "lent расходится с карточкой"
    assert free == [w.devices.get(d.id) for d in free], "unassigned расходится с карточкой"
    paired = [d for d in held if d.pair is not None]
    assert len(paired) == 2 and all((d.twin_of is not None) == show_new for d in paired)


def test_held_and_lent_cost_the_same_on_3_and_30(w, monkeypatch):
    p = w.user(OWNER, limit=0)
    first = _lent(w, p, 3)
    h = _holder(w, first[0])
    q = traced(monkeypatch)
    reads = {"held": lambda: w.devices.held(h), "lent": lambda: w.devices.lent(p)}

    def cost(read) -> int:
        q.reset()
        read()
        return q.selects()
    few = {k: cost(r) for k, r in reads.items()}
    _lent(w, p, 27, 3)
    many = {k: cost(r) for k, r in reads.items()}
    assert len(w.devices.held(h)) == len(w.devices.lent(p)) == 30
    assert many == few, "сторона переданного читается на каждое устройство"
