"""Подсеть для выдачи адреса спрашивается у службы хоста до замка выдачи: пока чтение подсети ждёт,
замок свободен, и вызов, которому подсеть не нужна, не ждёт.

Цена ошибки: зависшая служба хоста держала бы замок выдачи весь срок чтения — заведение устройств,
двойники окна переезда и первое устройство администратора вставали бы за ним.
"""
from __future__ import annotations

import threading

import pytest

from ._make import NEXT

_GUARD = 10                                              # предохранитель от зависания теста, не ожидание


class _Gate:
    """Подставная `Peering.prefix`, которая ждёт, пока тест её не отпустит."""

    def __init__(self, w) -> None:
        self.entered, self.released = threading.Event(), threading.Event()
        self._prefixes = w.wires.prefixes
        w.wires.port.reset("prefix").answer_with("prefix", self._prefix)

    def _prefix(self, iface):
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


@pytest.mark.parametrize("waiting", ["add", "twin_add"])
def test_the_issue_lock_is_free_while_the_subnet_is_read(w, waiting):
    p = w.user(700)
    single = w.dev(p, "single")                          # заведено до окна: пары нет
    w.wires.window()
    w.window.open()
    paired = w.dev(p, "paired")
    twin = next(x.id for x in w.devices.pair(paired) if x.twin_of is not None)
    gate = _Gate(w)
    slow = (lambda: w.dev(p, "slow")) if waiting == "add" else (lambda: w.devices.twin_add(single, NEXT))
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
