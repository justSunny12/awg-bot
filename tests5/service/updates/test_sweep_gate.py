"""Уборка снимка данных прежней версии у шлюза — только пока в открытой сессии сервер не ниже установленного (порт
`updates.SweepGate`); иначе — пропуск до следующего такта, строка журнала раз на состояние; «не узнать» — не убирать.
Сборка шлюза без порта — отказ сборки. Текст убранного снимка у шлюза — без команды возврата.

Цена ошибки: шлюз, вернувшийся на связь после отката парка, приходит без пути назад и остаётся новее сервера.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.core.update.model import PrevData

JOB = "updates.prev_sweep"


@pytest.mark.parametrize("gate", ["offline", "behind", "unknown"])
def test_the_gateway_keeps_its_snapshot_unless_the_server_is_not_below(make, caplog, gate):
    u = make(role="gateway")
    u.p.sweep.answer = gate
    u.p.host.answer("update.prev_sweep", PrevData(state="dropped", version="5.0.0", until=None))
    with caplog.at_level(logging.INFO, logger="awgbot.agent.updates"):
        u.st.tick(JOB)
        u.st.tick(JOB)
    assert "update.prev_sweep" not in u.p.host.ops(), "снимок убран при сервере ниже или без сессии"
    assert len([r for r in caplog.records if "уборка по сроку отложена" in r.getMessage()]) == 1
    u.p.sweep.answer = "yes"
    u.st.tick(JOB)
    assert "update.prev_sweep" in u.p.host.ops()
    told = u.st.events.of("evt_softwareUpdate_prev_data_dropped")
    assert len(told) == 1 and told[0].fields.get("gateway") is True


def test_a_gateway_without_the_sweep_port_is_not_assembled(tmp_path, monkeypatch):
    from awgbot.agent.updates import build as updates_build
    from tests5.kit import stand
    from ._make import _deps, ports
    p = ports(tmp_path)
    deps = _deps(p, "gateway")
    deps.pop("sweep")
    with pytest.raises(AssemblyError):
        stand(updates_build.build, "updates", tmp_path, role="gateway", **deps)
