"""Снимок серверу будит сам замер, в конце: к побудке `health` этого замера уже в базе; и сорвавшийся замер снимок
будит.

Цена ошибки: снимок такта несёт выход наружу и сети соседей прошлого такта, и больше его никто не будит — сервер
видит шлюз с отставанием на период монитора; замер, сорвавшийся на середине, оставляет сервер без снимка.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.state import State
from tests5.kit import sched as sched_kit

from ._make import PUSH, chk, mon_stand, tick, warm


def _health(st) -> str | None:
    return State(st.kernel, "st_gw_mon", owner="gw.mon").get("health")


def _watch_push(st, monkeypatch) -> list[str | None]:
    """`health` в базе в момент каждой просьбы разбудить снимок."""
    seen: list[str | None] = []
    wake = sched_kit._Timer.wake

    def wrapped(self, name: str) -> None:
        if name == PUSH:
            seen.append(_health(st))
        wake(self, name)
    monkeypatch.setattr(sched_kit._Timer, "wake", wrapped)
    return seen


def test_the_tick_wakes_the_snapshot_after_its_health_is_stored(tmp_path, monkeypatch):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    before = _health(st)
    seen = _watch_push(st, monkeypatch)
    scene.checks = (chk("chains", False),)                        # тот же замер не переписывается
    tick(st, scene)
    assert PUSH in st.sched.woken(), "такт монитора не разбудил снимок"
    assert seen and seen[-1] == _health(st) != before, "снимок разбужен до записи замера этого такта"


def test_the_refresh_wakes_the_snapshot_after_its_health_is_stored(tmp_path, monkeypatch):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    st.sched.run_woken()
    before = _health(st)
    seen = _watch_push(st, monkeypatch)
    scene.clock.shift(minutes=1)
    scene.checks = (chk("chains", False),)
    st.api.refresh()
    assert PUSH in st.sched.woken(), "«обновить сейчас» не разбудило снимок"
    assert seen and seen[-1] == _health(st) != before, "снимок разбужен до записи замера"


def test_a_tick_broken_after_the_facts_still_wakes_the_snapshot(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    st.sched.run_woken()

    def boom(_args) -> None:
        raise RuntimeError("DUMMY")
    scene.listeners[("gw.sshaccess", "follow")] = boom
    with pytest.raises(RuntimeError):
        tick(st, scene)
    assert ("gw.host", "observed") in [(who, op) for who, op, _ in scene.journal]
    assert PUSH in st.sched.woken(), "сорвавшийся замер не разбудил снимок"
