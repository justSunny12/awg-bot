"""Стенд updates: модуль своей сборкой над подставной службой хоста (`u.p.host`), GitHub за `net4.urlopen`
(`u.p.gh`), каталогом меток установщика (`u.p.marks`) и слотами шлюзов (`u.p.fleet`).

Стенд по умолчанию — сервер на сборке из выпуска установленной версии (метка `installed-digest`), шаги старта
исполнены, процесс запущен раньше окна старта набора (`U.restart` — запущен сейчас). `make(...)` — стенд со своими
слотами, ролью, настройками; `u.st` — стенд модуля, `u.api` — его исполнитель.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from tests5.kit import Stand

from ._make import Gw, Ports, aged, ports, restart, updates_stand


@dataclass
class U:
    st: Stand
    p: Ports
    monkeypatch: Any

    @property
    def api(self) -> Any:
        return self.st.api

    def restart(self) -> "U":
        """Перезапуск агента: процесс запущен сейчас — окно старта набора открыто."""
        self.st = restart(self.st, self.p)
        return self


@pytest.fixture
def make(tmp_path, monkeypatch):
    made: list[int] = []

    def _make(*gws: Gw, active: int | None = None, role: str = "server", settings: dict[str, object] | None = None,
              p: Ports | None = None, start: bool = True) -> U:
        # второй стенд в том же тесте — над своей базой и своим каталогом меток (база стенда — файл каталога)
        root = tmp_path if not made else tmp_path / f"stand{len(made)}"
        root.mkdir(exist_ok=True)
        made.append(1)
        p = p or ports(root)
        p.fleet.add(*gws)
        p.fleet.active = active
        st, p = updates_stand(root, monkeypatch, role=role, p=p, settings=settings)
        aged(st)                                          # запущен давно; окно старта — тестам перезапуска
        if start:                                         # как сборка роли: шаги старта до первого вызова
            st.start()
        return U(st, p, monkeypatch)
    return _make


@pytest.fixture
def u(make) -> U:
    return make()
