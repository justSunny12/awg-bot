"""Закрытие клиента службы хоста: пулы закрывают свободные соединения сразу, занятые — когда вызов их вернёт;
вызов после закрытия не падает и своё соединение закрывает.

Цена ошибки: шаг остановки агента пустой — соединения к службе хоста висят до выхода процесса, а поток, не
дождавшийся остановки, падает на закрытом пуле посреди действия.
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from awgbot.agent.kernel.host import client as host_client
from awgbot.proto.transport.pool import Pool

LIMIT_S = 10.0


class Conn:
    via = "core"

    def __init__(self, gate: threading.Event | None = None, inside: threading.Event | None = None) -> None:
        self.closed = False
        self._gate, self._inside = gate, inside

    def call(self, method: str, params: Any = None, **kw: Any) -> Any:
        if self._gate is not None and self._inside is not None:
            self._inside.set()
            self._gate.wait(LIMIT_S)
        return {"ok": method}

    def close(self) -> None:
        self.closed = True


def test_a_free_connection_is_closed_with_the_pool():
    made: list[Conn] = []
    pool = Pool(lambda: made.append(Conn()) or made[-1], 2, via="core")
    pool.call("iface.heads", {})
    pool.close()
    assert [c.closed for c in made] == [True]


def test_a_busy_connection_is_closed_when_its_call_returns():
    gate, inside = threading.Event(), threading.Event()
    made: list[Conn] = []
    pool = Pool(lambda: made.append(Conn(gate, inside)) or made[-1], 2, via="core")
    call = threading.Thread(target=pool.call, args=("iface.heads", {}))
    call.start()
    assert inside.wait(LIMIT_S)
    pool.close()
    assert not made[0].closed, "соединение закрыто посреди вызова"
    gate.set()
    call.join(LIMIT_S)
    assert made[0].closed


def test_a_call_after_the_close_goes_and_closes_its_connection():
    made: list[Conn] = []
    pool = Pool(lambda: made.append(Conn()) or made[-1], 2, via="core")
    pool.close()
    assert pool.call("iface.heads", {}) == {"ok": "iface.heads"}
    assert [c.closed for c in made] == [True]


def test_the_host_client_closes_its_pools(monkeypatch: pytest.MonkeyPatch):
    made: list[Conn] = []
    real = host_client.lanes
    got: list[host_client.Lanes] = []

    def lanes(one: Any, **kw: Any) -> host_client.Lanes:
        got.append(real(lambda: made.append(Conn()) or made[-1], **kw))
        return got[-1]
    monkeypatch.setattr(host_client, "lanes", lanes)
    host = host_client.HostClient.connect("/nonexistent/core.sock")
    got[0].calls.call("iface.heads", {})
    got[0].long.call("peers.read", {})
    host.close()
    assert len(made) == 2 and all(c.closed for c in made)
