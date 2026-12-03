"""Подсеть для выдачи адреса спрашивается у службы хоста до замка выдачи: пока чтение подсети ждёт,
замок свободен, и вызов, которому подсеть не нужна, не ждёт. Что изменилось, пока подсеть читалась, —
проверяется под замком заново.

Цена ошибки: зависшая служба хоста держала бы замок выдачи весь срок чтения — заведение устройств,
двойники окна переезда и первое устройство администратора вставали бы за ним; а проверка, не повторённая
после чтения, выдала бы первое устройство администратора дважды или родила бы два двойника одной записи.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.devices.store import Store
from awgbot.proto.errors import ApiError

from ._make import NEXT

_GUARD = 10                                              # предохранитель от зависания теста, не ожидание


class _Gate:
    """Подставная `Peering.prefix`, которая ждёт, пока тест её не отпустит; `both` — вошли двое."""

    def __init__(self, w) -> None:
        self.entered, self.both, self.released = threading.Event(), threading.Event(), threading.Event()
        self._n = 0
        self._lock = threading.Lock()
        self._prefixes = w.wires.prefixes
        w.wires.port.reset("prefix").answer_with("prefix", self._prefix)

    def _prefix(self, iface):
        with self._lock:
            self._n += 1
            if self._n >= 2:
                self.both.set()
        self.entered.set()
        self.released.wait()
        return self._prefixes[iface]


def _run(fn) -> tuple[threading.Thread, dict, threading.Event]:
    out: dict = {}
    done = threading.Event()

    def body() -> None:
        try:
            out["ok"] = fn()
        except BaseException as e:                       # noqa: BLE001 — отказ сверяет тест
            out["err"] = e
        finally:
            done.set()
    t = threading.Thread(target=body, daemon=True)
    t.start()
    return t, out, done


@pytest.mark.parametrize("waiting", ["add", "twin_add", "admin_device"])
def test_the_issue_lock_is_free_while_the_subnet_is_read(w, waiting):
    w.admin(1)
    p = w.user(700)
    single = w.dev(p, "single")                          # заведено до окна: пары нет
    w.wires.window()
    w.window.open()
    paired = w.dev(p, "paired")
    twin = next(x.id for x in w.devices.pair(paired) if x.twin_of is not None)
    gate = _Gate(w)
    slow = {"add": lambda: w.dev(p, "slow"), "twin_add": lambda: w.devices.twin_add(single, NEXT),
            "admin_device": lambda: w.devices.admin_device(False)}[waiting]
    t, out, done = _run(slow)
    try:
        assert gate.entered.wait(_GUARD), "чтение подсети не начато"
        _, quick, quick_done = _run(lambda: w.devices.twin_add(paired, NEXT))
        assert quick_done.wait(_GUARD), "вызов без подсети ждёт чтения подсети"
        assert quick == {"ok": twin}
        assert not done.is_set()
    finally:
        gate.released.set()
    assert done.wait(_GUARD)
    t.join(_GUARD)
    assert "err" not in out, out.get("err")
    addresses = [str(x.address) for x in w.devices.all()]
    assert len(addresses) == len(set(addresses)), "один адрес выдан дважды"


def test_a_mark_set_while_the_subnet_is_read_is_issued(w):
    adm = w.admin(1)
    gate = _Gate(w)
    puts = len(w.wires.port.calls_of("put"))
    t, out, done = _run(lambda: w.devices.admin_device(False))
    try:
        assert gate.entered.wait(_GUARD), "чтение подсети не начато"
        store = Store(w.kernel)
        with store.tx(immediate=True):
            store.bootstrap_put(0)                       # первое устройство выдано другим путём, пока читалась подсеть
    finally:
        gate.released.set()
    assert done.wait(_GUARD)
    t.join(_GUARD)
    err = out.get("err")
    assert isinstance(err, ApiError) and (err.name, err.data.get("why")) == ("failed", "issued"), out
    assert w.devices.of_profile(adm) == [], "вторая запись первого устройства"
    assert len(w.wires.port.calls_of("put")) == puts


def test_two_twins_of_one_device_waiting_for_the_subnet_are_one(w):
    p = w.user(700)
    single = w.dev(p, "single")
    w.wires.window()
    w.window.open()
    gate = _Gate(w)
    puts = len(w.wires.port.calls_of("put"))
    one, out1, done1 = _run(lambda: w.devices.twin_add(single, NEXT))
    two, out2, done2 = _run(lambda: w.devices.twin_add(single, NEXT))
    try:
        assert gate.both.wait(_GUARD), "оба вызова должны ждать подсеть"
    finally:
        gate.released.set()
    assert done1.wait(_GUARD) and done2.wait(_GUARD)
    one.join(_GUARD)
    two.join(_GUARD)
    assert "ok" in out1 and out1 == out2, (out1, out2)
    assert len(w.wires.port.calls_of("put")) == puts + 1, "пир двойника поставлен дважды"
    assert [x.id for x in w.devices.pair(single)][1:] == [out1["ok"]]


def test_a_window_gone_while_its_subnet_is_read_refuses_no_iface(w):
    p = w.user(700)
    single = w.dev(p, "single")
    w.wires.window()
    w.window.open()
    gate = _Gate(w)
    puts = len(w.wires.port.calls_of("put"))
    t, out, done = _run(lambda: w.devices.twin_add(single, NEXT))
    try:
        assert gate.entered.wait(_GUARD), "чтение подсети не начато"
        w.wires.lanes = w.wires.lanes[:1]                # окно сняли, пока читалась его подсеть
    finally:
        gate.released.set()
    assert done.wait(_GUARD)
    t.join(_GUARD)
    err = out.get("err")
    assert isinstance(err, ApiError) and (err.name, err.data.get("why"), err.data.get("iface")) == \
        ("failed", "no_iface", NEXT), out
    assert len(w.wires.port.calls_of("put")) == puts and len(w.devices.pair(single)) == 1
