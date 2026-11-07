"""Зонды маршрутизации (infra/routing/probes.py): задержка последнего удавшегося
коннекта хранится по метке — зонд фичи (ROUTING_FWMARK) и зонды слотов
(1 << slot) ходят разными путями, и один не затирает отметку другого.

Цена ошибки: доктор маршрутизации показывает задержку не того шлюза — «через
шлюз 900 мс» о здоровом пути после зонда слота через медленный.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.infra.routing import probes

pytestmark = pytest.mark.unit


class _Exec:
    """Подставной исполнитель зонда: цель `10.0.0.99` не отвечает, остальные — за 7 мс;
    `calls` — (метка, цели) каждого вопроса."""
    calls: list = []

    def probe(self, targets, timeout, mark):
        _Exec.calls.append((mark, [h for h, _p in targets]))
        ok = any(h != "10.0.0.99" for h, _p in targets)
        return ok, (7 if ok else None)


def test_each_mark_keeps_its_own_latency(monkeypatch):
    monkeypatch.setattr(probes.backend, "get", lambda: _Exec())
    monkeypatch.setattr(probes, "_last_probe_ms", {})
    assert probes._tcp_probe(["1.1.1.1"], 443, 1.0) is True                 # зонд фичи
    feature = probes.last_probe_latency_ms()
    assert feature == 7
    assert probes._tcp_probe(["10.0.0.99"], 443, 1.0, mark=1 << 3) is False  # зонд слота 3 — мимо
    assert probes.last_probe_latency_ms(1 << 3) is None
    assert probes.last_probe_latency_ms() == feature, "зонд слота затёр отметку зонда фичи"
    assert probes.last_probe_latency_ms(config.ROUTING_FWMARK) == feature
    assert [m for m, _t in _Exec.calls] == [config.ROUTING_FWMARK, 1 << 3], "метка не дошла до исполнителя"
