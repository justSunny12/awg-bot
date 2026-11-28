"""Включение переезда, когда цель окна новее поколения поставки (код откатился после подготовки).

Цена ошибки: двойники рождаются под ядро, которого поставка не несёт, а финал берёт её идентификатор протокола.
"""
from __future__ import annotations

from tests5.kit import refused


def _window_of_2(make):
    w = make(supply=(2, "DUMMY-PROTO-2"))
    p = w.user(700, "Ann")
    w.dev(p)
    w.prepared()
    return w


def _start(w):
    with w.admin_as():
        return w.migration.start()


def test_a_window_aimed_past_the_supply_does_not_start(make):
    w = _window_of_2(make)
    assert w.lock is not None
    w.lock.write_text("AWG_GENERATION=1\nAWG_PROTOCOL_ID=DUMMY\n")
    e = refused(_start, w)
    assert (e.data["why"], e.data["generation"], e.data["supply"]) == ("supply", 2, 1)
    assert w.resolver.calls_of("moving_start") == [] and w.migration.state().stage == "prepared"


def test_an_unread_supply_refuses_the_same_way(make):
    w = _window_of_2(make)
    assert w.lock is not None
    w.lock.unlink()
    e = refused(_start, w)
    assert (e.data["why"], e.data["supply"]) == ("supply", 0)
    assert w.resolver.calls_of("moving_start") == []


def test_an_unread_generation_file_refuses_as_unavailable(make):
    w = _window_of_2(make)
    w.host.reset("host.awg_gen").refuse("host.awg_gen", "failed", why="read")
    e = refused(_start, w)
    assert (e.name, e.data.get("op")) == ("unavailable", "host.awg_gen")
    assert w.resolver.calls_of("moving_start") == [] and w.migration.state().stage == "prepared"


def test_a_window_aimed_at_the_supply_starts(make):
    w = _window_of_2(make)
    assert _start(w).started is True
