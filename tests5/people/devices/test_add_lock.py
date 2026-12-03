"""Места под замком модуля, профиль-держатель без своих устройств, переданное устройство администратора.

Цена ошибки: два добавления разом (или добавление с переводом) занимают последнее место оба — «2 из 1»;
профилю-держателю заводится устройство, и приглашение этого человека потом не активируется; переданное
другу устройство администратора остаётся в SSH-доступе, у шлюзов и в обзоре SMB, а конфиг друга несёт
резолвер администратора.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ..users._make import why
from ._race import StateGate, run as _run, spy_lock


def _outcome(out):
    if "ok" in out:
        return "ok"
    return out["err"].data.get("why") or out["err"].name


def _first_held_in_issue(w, fn):
    """`fn` в потоке, придержанный под замком выдачи — до записи устройства (на чтении занятых адресов)."""
    gate = w.wires.hold("occupied")
    out, done = _run(fn)
    assert gate.entered.wait(10)
    return gate, out, done


def test_add_to_a_holder_profile_is_refused_before_anything_is_made(w):
    a = w.user(700)
    d = w.dev(a)
    w.hand(d, 700, 800)
    holder = w.devices.get(d).holder
    peers = dict(w.wires.peers)
    with pytest.raises(ApiError) as e:
        w.devices.add(holder, "x")
    assert why(e) == ("failed", "holder")
    assert w.devices.of_profile(holder) == [] and w.wires.peers == peers


def _waits(spy, done):
    """Второй вызов дошёл до замка, который держит первый, — или вернулся, не встав к нему."""
    assert spy.settled.wait(10)
    assert spy.waiting.is_set() and not done.is_set(), "второй вызов не ждал замка"


def test_two_adds_at_once_on_the_last_seat_take_it_once(w):
    p = w.user(700, limit=1)
    spy = spy_lock(w)
    gate, first, done1 = _first_held_in_issue(w, lambda: w.devices.add(p, "a"))
    second, done2 = _run(lambda: w.devices.add(p, "b"), also=spy.settled)
    _waits(spy, done2)                                   # счёт мест вне замка второй уже прошёл
    gate.go.set()
    assert done1.wait(10) and done2.wait(10)
    assert sorted([_outcome(first), _outcome(second)]) == ["no_seat", "ok"]
    s = w.devices.seats(p)
    assert (s.used, s.limit) == (1, 1) and len(w.wires.addresses()) == 1


def test_two_admin_adds_with_a_seat_at_once_raise_the_limit_to_the_used(w):
    p = w.user(700, limit=1)
    w.dev(p)
    spy = spy_lock(w)
    gate, first, done1 = _first_held_in_issue(w, lambda: w.devices.add(p, "a", add_slot=True))
    second, done2 = _run(lambda: w.devices.add(p, "b", add_slot=True), also=spy.settled)
    _waits(spy, done2)
    gate.go.set()
    assert done1.wait(10) and done2.wait(10)
    assert (_outcome(first), _outcome(second)) == ("ok", "ok")
    s = w.devices.seats(p)
    assert (s.used, s.limit) == (3, 3)


def test_a_move_and_an_add_at_once_on_the_last_seat_take_it_once(w):
    p, q = w.user(700, limit=1), w.user(701, "B")
    d = w.dev(q)
    spy = spy_lock(w)
    gate = StateGate(w)
    first, done1 = _run(lambda: w.devices.move(d, p))
    assert gate.entered.wait(10)                         # перевод держит замок и ещё не записан
    second, done2 = _run(lambda: w.devices.add(p, "a"), also=spy.settled)
    _waits(spy, done2)                                   # добавление прошло счёт мест вне замка
    gate.go.set()
    assert done1.wait(10) and done2.wait(10)
    assert (_outcome(first), _outcome(second)) == ("ok", "no_seat")
    assert w.devices.seats(p).used == 1 and w.devices.get(d).profile == p


@pytest.mark.parametrize("window", [False, True])
def test_a_held_device_of_the_admin_is_not_an_admin_device(w, window):
    if window:
        w.wires.window()
        w.window.open()
    adm = w.admin(1)
    with w.as_(1):
        d = w.devices.add(adm, "Laptop").id
    both = sorted(str(x.address) for x in w.devices.pair(d))
    assert sorted(w.devices.admin_addresses()) == both and w.devices.secret(d).holder is None
    w.hand(d, 1, 800)
    holder = w.devices.get(d).holder
    assert w.devices.admin_addresses() == [], "переданное другу осталось устройством администратора"
    assert {w.devices.secret(x.id).holder for x in w.devices.pair(d)} == {holder}
    with w.as_(1):
        w.devices.move(d, w.user(702, "C"))
        w.devices.move(d, adm)
    assert sorted(w.devices.admin_addresses()) == both and w.devices.secret(d).holder is None
