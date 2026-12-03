"""Перевод под замком модуля: перевод нынешнему владельцу, два перевода разом, код передачи и переход к
держателю посреди перевода, живой код после перевода, перевыпуск ключей во время перевода.

Цена ошибки: повтор нажатия переводит второй раз и пишет людям дважды; при двух переводах разом устройству
возвращается ключ прежнего держателя, а на адресе остаётся лишний пир; код передачи, предъявленный посреди
перевода, отдаёт устройство новому владельцу вместе с чужим держателем; ссылка прежнего владельца после
перевода делает друга держателем у нового.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.proto.errors import ApiError

from ..users._make import why
from ._make import MAIN, NEXT

_GRACE = 0.3                 # окно, в которое вызов без замка успел бы пройти; верный путь от него не зависит


def _run(fn) -> tuple[dict, threading.Event]:
    out: dict = {}
    done = threading.Event()

    def body() -> None:
        try:
            out["ok"] = fn()
        except BaseException as e:                       # noqa: BLE001 — отказ сверяет тест
            out["err"] = e
        finally:
            done.set()
    threading.Thread(target=body, daemon=True).start()
    return out, done


def _pub(w, d):
    return w.devices.secret(d).public_key


def _peers_at(w, address, iface=MAIN):
    return [pub for pub, a in w.wires.peers[iface].items() if a == str(address)]


def _held(w, tg=700, limit=0):
    a = w.user(tg, "A", limit=limit)
    d = w.dev(a)
    w.hand(d, tg, 800)
    return a, d, w.devices.get(d).holder


def _on_state(w, act):
    """Первое чтение окна переезда (перевод читает его между строкой и транзакцией) делает `act`."""
    fired: list[int] = []

    def state():
        if not fired:
            fired.append(1)
            act()
        return w.window.state
    w.window.port.reset("state").answer_with("state", state)


def _moved_events(w):
    return [e.variant for e in w.events("devices").of("evt_device_reassigned")]


# ── нынешнему владельцу ──────────────────────────────────────────────────────

def test_a_move_to_the_current_owner_is_refused_and_changes_nothing(w):
    a, d, holder = _held(w)
    old, signals = _pub(w, d), len(w.signals())
    w.events("devices").clear()
    moved_before = len(w.life.of("device_moved"))
    with pytest.raises(ApiError) as e:
        w.devices.move(d, a)
    assert why(e) == ("failed", "own_device")
    assert (w.devices.get(d).holder, _pub(w, d)) == (holder, old), "у держателя забрали устройство или ключ"
    assert _moved_events(w) == [] and len(w.life.of("device_moved")) == moved_before
    assert len(w.signals()) == signals


def test_a_second_move_in_a_row_is_refused_and_the_words_go_once(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    d = w.dev(a)
    w.events("devices").clear()
    w.devices.move(d, b)
    with pytest.raises(ApiError) as e:
        w.devices.move(d, b)
    assert why(e) == ("failed", "own_device")
    assert sorted(_moved_events(w)) == ["from", "to"]


# ── два перевода и перевыпуск разом ──────────────────────────────────────────

def test_two_moves_of_a_held_device_to_one_profile_at_once_move_it_once(w):
    a, d, _ = _held(w)
    b = w.user(701, "B")
    old = _pub(w, d)
    gate = w.wires.hold("put")
    first, done1 = _run(lambda: w.devices.move(d, b))
    assert gate.entered.wait(10)
    second, done2 = _run(lambda: w.devices.move(d, b))
    assert not done2.wait(_GRACE), "второй перевод не ждал первого"
    gate.go.set()
    assert done1.wait(10) and done2.wait(10)
    assert first["ok"].rekeyed is True
    assert why_of(second) == ("failed", "own_device")
    now = _pub(w, d)
    assert now != old and _peers_at(w, w.devices.get(d).address) == [now], "на адресе не один пир записи"


def why_of(out):
    e = out["err"]
    return e.name, e.data.get("why")


def test_a_second_move_without_a_seat_keeps_the_key_of_the_first(w):
    a, d, _ = _held(w)
    b, c = w.user(701, "B"), w.user(702, "C", limit=1)
    w.dev(c)
    gate = w.wires.hold("put")
    first, done1 = _run(lambda: w.devices.move(d, b))
    assert gate.entered.wait(10)
    second, done2 = _run(lambda: w.devices.move(d, c))
    gate.go.set()
    assert done1.wait(10) and done2.wait(10)
    assert "ok" in first and why_of(second) == ("failed", "no_seat")
    now = _pub(w, d)
    assert w.devices.get(d).profile == b
    assert _peers_at(w, w.devices.get(d).address) == [now], "отказ второго вернул ключ прежнего держателя"


def test_a_rekey_during_a_move_waits_for_it(w):
    a, d, _ = _held(w)
    b = w.user(701, "B")
    gate = w.wires.hold("put")
    first, done1 = _run(lambda: w.devices.move(d, b))
    assert gate.entered.wait(10)
    second, done2 = _run(lambda: w.devices.rekey(d))
    assert not done2.wait(_GRACE), "перевыпуск не ждал перевода"
    gate.go.set()
    assert done1.wait(10) and done2.wait(10)
    assert "ok" in first and "ok" in second
    assert _peers_at(w, w.devices.get(d).address) == [_pub(w, d)]


# ── посреди перевода ─────────────────────────────────────────────────────────

def test_a_code_claimed_in_the_middle_of_a_move_makes_it_stale(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    d = w.dev(a)
    with w.as_(700):
        code = w.devices.handover(d).code
    old = _pub(w, d)

    def claim():
        with w.as_(800):
            w.identity.claim(code, "", "")
    _on_state(w, claim)
    w.events("devices").clear()
    with pytest.raises(ApiError) as e:
        w.devices.move(d, b)
    assert e.value.name == "stale"
    got = w.devices.get(d)
    assert got.profile == a and got.holder is not None, "устройство ушло вместе с чужим держателем"
    assert _pub(w, d) == old and _moved_events(w) == []


@pytest.mark.parametrize("to_heir", [False, True])
def test_a_holder_made_owner_in_the_middle_of_a_move(w, to_heir):
    a, d, _ = _held(w)
    c = w.user(702, "C")
    heir = w.users.create("Heir", 0).id                  # без предела: решает сверка, а не счёт мест
    old = _pub(w, d)
    _on_state(w, lambda: w.devices.rehome(d, heir))
    with pytest.raises(ApiError) as e:
        w.devices.move(d, heir if to_heir else c)
    assert (e.value.name, e.value.data.get("why")) == (("failed", "own_device") if to_heir else ("stale", None))
    assert w.devices.get(d).profile == heir and _pub(w, d) == old
    assert all(args[2] == "rehomed" for _, args in w.life.of("device_moved")), "перевод позвал device_moved"


# ── живой код передачи ───────────────────────────────────────────────────────

@pytest.mark.parametrize("window", [False, True])
def test_a_live_handover_code_dies_with_the_move(w, window):
    if window:
        w.wires.window()
        w.window.open()
    a, b = w.user(700, "A"), w.user(701, "B")
    d = w.dev(a)
    with w.as_(700):
        code = w.devices.handover(d).code
    moved = w.devices.move(d, b)
    assert moved.device.handover is False
    with w.as_(800), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e) == ("failed", "code_unknown")
    assert w.devices.get(d).holder is None and w.devices.get(d).profile == b
    if window:
        assert len(w.devices.pair(d)) == 2 and NEXT in {str(x.iface) for x in w.devices.pair(d)}
