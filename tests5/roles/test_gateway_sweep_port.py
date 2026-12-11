"""Порт «можно ли убирать снимок данных прежней версии» привязан сборкой роли: у шлюза — исполнением над модулем
`gw.upd` этой же сборки (канал собирается позже `updates`, привязка поздняя), у сервера порта нет.

Цена ошибки: порт не привязан — такт уборки снимка падает на каждом запуске, или (привязан к чужому модулю) шлюз
судит о сессии с сервером не своего канала и убирает снимок, пока сервер ниже, — вернуться вслед за сервером шлюзу
потом не из чего.
"""
from __future__ import annotations

from awgbot.agent.gw.upd import serves as upd_serves

from ._make import assemble


def _sweep(rig):
    return rig.assembled.of("updates").api._c.sweep                             # type: ignore[attr-defined]


def test_the_gateway_binds_the_sweep_port_over_its_own_upd_module(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch)
    port = _sweep(rig)
    assert port is not None, "у шлюза порт уборки снимка не назван сборкой"
    got = port.get()
    assert isinstance(got, upd_serves.SweepGate), f"порт уборки снимка привязан не исполнением gw.upd: {got!r}"
    assert got._ctx is rig.assembled.of("gw.upd").api._ctx, "порт уборки снимка — над чужим модулем gw.upd"
    assert got.gate() != "yes", "шлюз без сессии с сервером разрешил убирать снимок"


def test_the_server_has_no_sweep_port(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch, role="server")
    assert _sweep(rig) is None, "у сервера назван порт уборки снимка — уборка зависела бы от шлюза"
