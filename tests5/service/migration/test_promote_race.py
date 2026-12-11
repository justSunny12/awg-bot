"""Гонка двух потоков на файле базы: повышение окна (`finish`) и рождение устройства на основном (`devices.add`).

Обе транзакции берут замок записи с первой строки, поэтому идут одна за другой в любом порядке: повышение первым —
рождение видит отметку ожидания перезапуска и отвечает `busy{restart}`, записи нет; рождение первым — сверка в
транзакции повышения видит запись без двойника, повышения нет, переезд идёт, запись названа в `failed`. Порядок
задают события, а не таймеры.

Цена ошибки: запись, родившаяся в миг повышения, ложится на интерфейс, который погаснет, — человек получает
неработающий конфиг, а уборка прежнего снимает запись молча.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from awgbot.agent.devices import _add, _core
from awgbot.agent.migration import _promote
from awgbot.proto.errors import ApiError

from .test_finish import _admin, _moving

WAIT = 10


def _thread(fn: Callable[[], Any], out: dict[str, Any], key: str) -> threading.Thread:
    def run() -> None:
        try:
            out[key] = fn()
        except BaseException as e:                         # noqa: BLE001 — исход потока судит тест
            out[key] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _add_late(w, p) -> Callable[[], Any]:
    tg = w.tg_of(p)

    def add() -> Any:
        with w.as_(tg):
            return w.devices.add(p, "Late").id
    return add


def _late(w) -> list[Any]:
    return [d for d in w.devices.all() if d.name == "Late"]


def test_the_promotion_first_makes_the_birth_wait_and_answer_busy(w, monkeypatch):
    p, _ = _moving(w)
    a_in, b_ready = threading.Event(), threading.Event()
    real_unsettled = _promote._unsettled

    def unsettled(c, new):
        a_in.set()                                         # повышение держит замок записи
        assert b_ready.wait(WAIT)
        return real_unsettled(c, new)
    monkeypatch.setattr(_promote, "_unsettled", unsettled)
    real_free = _add.free

    def free(core, lane, prefix):
        got = real_free(core, lane, prefix)
        b_ready.set()                                      # рождение — перед своей транзакцией
        return got
    monkeypatch.setattr(_add, "free", free)
    b_done = threading.Event()

    def held_promote(iface):
        # роли не меняются, пока добавление не кончилось: его останавливает только отметка ожидания перезапуска,
        # а не смена основной полосы
        assert b_done.wait(WAIT)
        return w.peers._promote(iface)
    w.peers.api.reset("iface_promote").answer_with("iface_promote", held_promote)
    add = _add_late(w, p)

    def add_then_release() -> Any:
        try:
            return add()
        finally:
            b_done.set()
    out: dict[str, Any] = {}
    ta = _thread(lambda: _admin(w, w.migration.finish), out, "finish")
    assert a_in.wait(WAIT)
    tb = _thread(add_then_release, out, "add")
    ta.join(WAIT)
    tb.join(WAIT)
    assert not isinstance(out["finish"], BaseException), repr(out["finish"])
    assert out["finish"].promoted is not None and out["finish"].failed == [], out["finish"]
    assert isinstance(out["add"], ApiError) and (out["add"].name, out["add"].data) == ("busy", {"why": "restart"}), \
        repr(out["add"])
    assert _late(w) == [], "запись легла на уходящий основной"


def test_the_birth_first_holds_the_promotion(w, monkeypatch):
    p, _ = _moving(w)
    a_ready, b_in, a_go = threading.Event(), threading.Event(), threading.Event()
    real_born = _core.Core.born

    def born(self, device, profile):
        b_in.set()                                         # рождение держит замок записи
        assert a_go.wait(WAIT)
        return real_born(self, device, profile)
    monkeypatch.setattr(_core.Core, "born", born)
    real_promote = _promote.promote

    def promote(c, win):
        a_ready.set()
        assert b_in.wait(WAIT)
        a_go.set()                                         # повышение просит замок, пока рождение его держит
        return real_promote(c, win)
    monkeypatch.setattr(_promote, "promote", promote)
    out: dict[str, Any] = {}
    ta = _thread(lambda: _admin(w, w.migration.finish), out, "finish")
    assert a_ready.wait(WAIT)
    tb = _thread(_add_late(w, p), out, "add")
    ta.join(WAIT)
    tb.join(WAIT)
    assert not isinstance(out["finish"], BaseException), repr(out["finish"])
    assert out["finish"].promoted is None and out["finish"].failed, out["finish"]
    assert w.migration.state().stage == "running", "повышение при записи, родившейся в его миг"
    assert [d.iface for d in _late(w) if d.twin_of is None] == ["awg0"], "запись не на основном или пропала"
