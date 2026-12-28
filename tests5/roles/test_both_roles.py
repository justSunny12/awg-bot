"""Что обещают обе роли одинаково: правило — у каждой операции каждого `Api`, имена тактов и задач — без повтора и от
своего модуля.

Цена ошибки: операция без правила — отказ провода; два такта с одним именем — планировщик заменит первый вторым, и
работа первого молча не делается.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.sched import module_of
from awgbot.proto.ops import ops_of

from ._make import Rig, assemble


@pytest.fixture(params=["gateway", "server"])
def rig(request, tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role=request.param)


def test_the_rule_table_covers_every_operation_of_every_api(rig):
    want = {f"{d.name}.{op}" for d in rig.defs for op in ops_of(d.api.Api, d.name)}
    have = set(rig.assembled.rules)
    assert not want - have, "операция без правила: " + ", ".join(sorted(want - have))
    assert not have - want, "правило без операции: " + ", ".join(sorted(have - want))


def test_tick_and_task_names_are_unique_and_belong_to_their_module(rig):
    jobs = [(m.name, j.name) for m in rig.assembled.modules for j in m.jobs]
    tasks = [(m.name, t.name) for m in rig.assembled.modules for t in m.tasks]
    for kind, items in (("такт", jobs), ("задача", tasks)):
        names = [n for _, n in items]
        assert len(names) == len(set(names)), f"{kind}: имя дважды — {sorted(n for n in names if names.count(n) > 1)}"
        stray = [n for owner, n in items if module_of(n) != owner]
        assert not stray, f"{kind} не своего модуля: {stray}"
