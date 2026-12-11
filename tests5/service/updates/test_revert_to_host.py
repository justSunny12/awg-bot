"""Версия возврата доходит до службы хоста: `revert(to)` и `revert_ready(to)` агента зовут `update.revert` и
`update.revert_ready` с той же версией; без версии — пусто (как прежде: удержание, затем прежнее под сторожем).

Цена ошибки: шлюз, которого сервер ведёт назад вслед за собой, проверяет и возвращает «прежнее» вместо версии
сервера — остаётся новее сервера или уходит не туда.
"""
from __future__ import annotations

import pytest

TO = "5.0.1"


@pytest.mark.parametrize("to", [TO, ""], ids=["to", "none"])
def test_the_version_of_a_revert_reaches_the_host(make, to):
    u = make(role="gateway")
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    assert u.api.revert_ready(to) is True
    u.api.revert(to)
    asked = [c.get("to", "") for c in u.p.host.calls_of("update.revert_ready")]
    done = [c.get("to", "") for c in u.p.host.calls_of("update.revert")]
    assert asked == [to, to], f"проверка возврата ушла службе хоста не с той версией: {asked}"
    assert done == [to], f"возврат ушёл службе хоста не с той версией: {done}"
