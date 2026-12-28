"""Журнал подставной службы хоста (`tests5/kit/hostlog.py`): вызов записан раньше отказа, отказ снимается, вызов внутри
транзакции отмечен.

Цена ошибки: тесты «хоста внутри транзакции не зовут» смотрят на пустой перечень отметок — журнал, который не
отмечает, сделал бы их зелёными навсегда.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from tests5.kit.hostlog import HostLog


def test_a_call_is_written_before_its_refusal_and_the_refusal_is_lifted():
    log = HostLog()
    run = log._logged("lan.x", lambda n: n + 1)
    log.refuse("lan.x", "failed", "timeout")
    with pytest.raises(HostRefused) as e:
        run(n=1)
    assert (e.value.refusal.op, e.value.refusal.code, e.value.refusal.why) == ("lan.x", "failed", "timeout")
    log.allow("lan.x")
    assert run(n=2) == 3
    assert log.journal == [("lan.x", {"n": 1}), ("lan.x", {"n": 2})]
    assert log.calls("lan.x") == [{"n": 1}, {"n": 2}] and log.ops("lan.") == ["lan.x"] * 2 and log.ops("fw.") == []


def test_only_a_call_inside_a_transaction_is_marked():
    log, inside = HostLog(), [False]
    run = log._logged("lan.x", lambda: None)
    run()
    log.in_tx = lambda: inside[0]
    run()
    inside[0] = True
    run()
    assert log.under_tx == ["lan.x"] and len(log.journal) == 3
