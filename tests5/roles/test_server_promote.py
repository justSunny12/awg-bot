"""Повышение окна на собранном сервере: настоящие `peers` и `devices` над одной базой — роли интерфейсов и имена у
записей одной транзакцией.

Цена ошибки: отказ на именах записей оставляет роли сменёнными — записи с пустым именем указывают не туда.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.core.iface.model import Params
from tests5.kit import FakeHost

from ._make import assemble


def test_a_refused_rename_of_the_records_rolls_the_roles_back(tmp_path, monkeypatch):
    host = FakeHost().answer("iface.params", Params(pub=base64.b64encode(b"\xab" * 32).decode(), port=51821, opts=()))
    rig = assemble(tmp_path, monkeypatch, role="server", host=host)
    peers = rig.assembled.of("peers").api
    store = rig.assembled.of("devices").api._core.store
    with rig.kernel.tx(owner="peers"):
        rig.kernel.conn().execute("INSERT INTO peer_iface VALUES ('awg1', 'moving', '10.8.2', '2026-01-01')")
    real = store.iface_promoted

    def renamed_then_refused(old, new):
        real(old, new)
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(store, "iface_promoted", renamed_then_refused)
    with pytest.raises(RuntimeError):
        peers.iface_promote("awg1")
    rows = [tuple(r) for r in rig.kernel.conn().execute("SELECT name, role FROM peer_iface ORDER BY name")]
    assert rows == [("awg1", "moving")], "роли сменились, хотя имена у записей откатились"
