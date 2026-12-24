"""Счёт ожиданий `select` по потокам: срок каждого ожидания и кто сейчас в нём стоит — без измерения времени.

`Selects(monkeypatch, "имя-потока", …)` подменяет `select.select` на время теста; считаются только потоки, чьё имя
начинается с названного. `parked(имя)` — поток сейчас в ожидании без срока (`None`): в простое он не проснётся.
"""
from __future__ import annotations

import select
import threading
from typing import Any


class Selects:
    def __init__(self, monkeypatch: Any, *names: str) -> None:
        self._names = tuple(names)
        self._lock = threading.Lock()
        self._asked: dict[str, list[float | None]] = {}
        self._inside: dict[str, float | None] = {}
        real = select.select
        me = self

        def counted(r: Any, w: Any, x: Any, timeout: float | None = None) -> Any:
            name = threading.current_thread().name
            if not name.startswith(me._names):
                return real(r, w, x, timeout)
            with me._lock:
                me._asked.setdefault(name, []).append(timeout)
                me._inside[name] = timeout
            try:
                return real(r, w, x, timeout)
            finally:
                with me._lock:
                    me._inside.pop(name, None)

        monkeypatch.setattr(select, "select", counted)

    def asked(self, name: str) -> list[float | None]:
        """Сроки ожиданий потока `name` по порядку."""
        with self._lock:
            return list(self._asked.get(name, []))

    def inside(self, name: str) -> bool:
        with self._lock:
            return name in self._inside

    def parked(self, name: str) -> bool:
        """Поток `name` стоит в ожидании без срока."""
        with self._lock:
            return name in self._inside and self._inside[name] is None


__all__ = ["Selects"]
