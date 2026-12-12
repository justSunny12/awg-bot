"""Уборка снимка данных прежней версии у шлюза по обычному сроку — только пока в открытой сессии сервер не ниже
установленного (порт `updates.SweepGate`); иначе — только по дальнему пределу установщика (`far`), строка журнала об
отсрочке раз на состояние; «не узнать» — тоже по дальнему. Сборка шлюза без порта — отказ сборки. Текст убранного
снимка у шлюза — без команды возврата.

Цена ошибки: шлюз, вернувшийся на связь после отката парка, приходит без пути назад и остаётся новее сервера; либо
отрезанный от сервера шлюз держит копию базы и секретов бессрочно.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.core.update.model import PrevData

JOB = "updates.prev_sweep"
NONE = PrevData(state="none", version="", until=None)
DROPPED = PrevData(state="dropped", version="5.0.0", until=None)


def _far(u) -> list[bool]:
    return [bool(c.get("far", False)) for c in u.p.host.calls_of("update.prev_sweep")]


@pytest.mark.parametrize("gate", ["offline", "behind", "unknown"])
def test_the_gateway_sweeps_by_the_far_limit_only_unless_the_server_is_not_below(make, caplog, gate):
    u = make(role="gateway")
    u.p.sweep.answer = gate
    u.p.host.answer("update.prev_sweep", NONE)
    with caplog.at_level(logging.INFO, logger="awgbot.agent.updates"):
        u.st.tick(JOB)
        u.st.tick(JOB)
    assert _far(u) == [True, True], "снимок убирается по обычному сроку при сервере ниже или без сессии"
    assert len([r for r in caplog.records if "уборка по обычному сроку отложена" in r.getMessage()
                and "уйдёт по дальнему пределу" in r.getMessage()]) == 1
    u.p.sweep.answer = "yes"
    u.p.host.reset("update.prev_sweep").answer("update.prev_sweep", DROPPED)
    u.st.tick(JOB)
    assert _far(u) == [True, True, False]
    told = u.st.events.of("evt_softwareUpdate_prev_data_dropped")
    assert len(told) == 1 and told[0].fields.get("gateway") is True and "far" not in told[0].fields


def test_a_snapshot_dropped_by_the_far_limit_is_told_with_its_term(make):
    """Убран по дальнему пределу — событие это называет: текст скажет «30 дней», а не обычные 7."""
    u = make(role="gateway")
    u.p.sweep.answer = "offline"
    u.p.host.answer("update.prev_sweep", DROPPED)
    u.st.tick(JOB)
    assert _far(u) == [True]
    told = u.st.events.of("evt_softwareUpdate_prev_data_dropped")
    assert len(told) == 1 and told[0].fields.get("gateway") is True and told[0].fields.get("far") is True


def test_the_server_sweeps_by_its_term(make):
    u = make(role="server")
    u.p.host.answer("update.prev_sweep", NONE)
    u.st.tick(JOB)
    assert _far(u) == [False]


def test_a_gateway_without_the_sweep_port_is_not_assembled(tmp_path, monkeypatch):
    from awgbot.agent.updates import build as updates_build
    from tests5.kit import stand
    from ._make import _deps, ports
    p = ports(tmp_path)
    deps = _deps(p, "gateway")
    deps.pop("sweep")
    with pytest.raises(AssemblyError):
        stand(updates_build.build, "updates", tmp_path, role="gateway", **deps)
