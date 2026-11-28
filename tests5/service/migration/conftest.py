"""Стенд migration: настоящие access, identity, users, devices, blocks под модулем переезда; соседи, которых модуль
только зовёт (`peers`, `traffic`, `resolver`, `slots`, `sshaccess`), — подставные; служба хоста — `w.host`.

`w.user(tg)` — профиль владельца, `w.dev(profile)` — его устройство из чата; `w.started()` — второй интерфейс поднят
и переезд включён администратором; `w.traffic.online(device)` — у записи есть рукопожатие; `w.counters()` — коммит
счётчиков `traffic` (будит такт наблюдения).
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Mig


@pytest.fixture
def w(tmp_path) -> Mig:
    m = Mig(tmp_path)
    m.admin()
    return m


@pytest.fixture
def make(tmp_path):
    def _make(**kw: Any) -> Mig:
        m = Mig(tmp_path, **kw)
        m.admin()
        return m
    return _make
