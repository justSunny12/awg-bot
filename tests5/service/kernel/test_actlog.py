"""Журнал действий ядра (`kernel/actlog.py`): кто из людей что сделал, срок и потолок.

Цена ошибки: в журнал попадают аргументы действия (ключи, пароли, токены) или такты самого агента
забивают его до потолка; цель действия, которую не смогли назвать, роняет строку целиком; уборка с
ошибочным сроком стирает журнал; вытеснение потолком проходит молча.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from awgbot.agent.kernel import actlog
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS
from awgbot.proto.idem import Outcome
from tests5.kit import FakeClock, kernel_db


@pytest.fixture
def k(tmp_path):
    kernel = kernel_db(tmp_path / "a.db")
    yield kernel
    kernel.close()


def rows(k) -> list[tuple[str, str, str, str, str]]:
    return [tuple(r) for r in k.conn().execute("SELECT actor, op, target, outcome, req FROM action_log ORDER BY id")]


def call(actor: str | None, op: str = "devices.add", rid: str = "r1") -> SimpleNamespace:
    return SimpleNamespace(actor=actor, op=op, rid=rid)


def test_only_people_are_written_and_without_the_arguments(k):
    log = ActionLog(k, target_of=lambda op, args: f"profile:{args['profile']}")
    args = {"profile": 12, "psk": "DUMMY-secret"}
    for actor in ("telegram:100200300", "cli:root", "system:sched", "guest:1", "adapter:telegram", "open:reserve",
                  None):
        log.on_act(call(actor), args, Outcome(result=1))      # type: ignore[arg-type]
    assert rows(k) == [("telegram:100200300", "devices.add", "profile:12", "ok", "r1"),
                       ("cli:root", "devices.add", "profile:12", "ok", "r1")]
    assert "DUMMY-secret" not in repr(rows(k)), "аргумент действия попал в журнал"


def test_a_refusal_is_written_by_its_code_and_a_failing_target_leaves_the_line_without_it(k):
    def broken(op: str, args: object) -> str:
        raise KeyError("DUMMY")

    ActionLog(k, target_of=broken).on_act(call("cli:root"), {}, Outcome(error=("denied", {})))  # type: ignore[arg-type]
    assert rows(k) == [("cli:root", "devices.add", "", "denied", "r1")]


def test_the_target_is_clipped(k):
    log = ActionLog(k, target_of=lambda op, args: "x" * 200)
    log.on_act(call("cli:root"), {}, Outcome())                                   # type: ignore[arg-type]
    assert len(rows(k)[-1][2]) <= actlog.TARGET_MAX


def test_lines_are_counters_not_data(k):
    kinds: list[str] = []
    k.on_commit(lambda c: kinds.append(c.kind))
    ActionLog(k).write("cli:root", "a.b")
    assert kinds == [COUNTERS]


def test_purge_removes_lines_past_their_days_and_a_term_under_a_day_is_not_applied(k):
    clock = FakeClock()
    log = ActionLog(k, clock=clock.now)
    log.write("cli:root", "old.one")
    clock.shift(days=10)
    log.write("cli:root", "new.one")
    assert log.purge(0).expired == 0 and len(rows(k)) == 2, "срок меньше дня стёр журнал"
    got = log.purge(7, batch=1)
    assert (got.expired, got.trimmed) == (1, 0) and [r[1] for r in rows(k)] == ["new.one"]
    assert got.since == actlog.stamp(clock.now())


def test_the_cap_trims_the_oldest_and_says_so_once_in_the_service_log(k, monkeypatch, caplog):
    """О вытеснении потолком — строка журнала службы уровня info (сколько и с какого момента), не событие."""
    monkeypatch.setattr(actlog, "ACTION_LOG_MAX", 10)
    clock = FakeClock()
    log = ActionLog(k, clock=clock.now)
    for n in range(10):
        clock.shift(minutes=1)
        log.write("cli:root", f"op.n{n}")
    caplog.set_level(logging.INFO, logger="awgbot.kernel")
    got = log.purge(30, batch=3)
    assert got.trimmed == 1 and [r[1] for r in rows(k)][0] == "op.n1", "вытеснены не самые старые"
    said = [r for r in caplog.records if r.name == "awgbot.kernel" and isinstance(r.args, tuple)
            and r.args[1:] == (1, got.since)]
    assert len(said) == 1 and said[0].levelno == logging.INFO, "вытеснение не сказано строкой журнала"
    caplog.clear()
    assert log.purge(30).trimmed == 0
    assert not [r for r in caplog.records if isinstance(r.args, tuple) and len(r.args) == 3], "сказано без вытеснения"
    clock.shift(days=31)
    assert log.purge(30).expired == 9 and rows(k) == [], "строки старше срока не убраны"


def test_lines_and_their_purge_are_named_by_the_kernel_and_wake_no_job_of_a_module(k):
    from awgbot.agent.kernel.db import KERNEL
    from awgbot.agent.kernel.sched import Job, OnDemand
    from awgbot.agent.roles import SERVER_ORDER
    from awgbot.agent.settings.model import KERNEL_SETTINGS
    from tests5.kit import DictConf

    from . import _make

    class Engine:
        def add_job(self, func, trigger, **kw):
            return object()

    sched = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER)
    sched.add_all([Job("traffic.count", OnDemand(), lambda: None, wake=("devices",), wake_counters=True)])
    owners: list[frozenset[str]] = []
    k.on_commit(lambda c: owners.append(c.owners))
    k.on_commit(sched.committed)
    clock = FakeClock()
    log = ActionLog(k, clock=clock.now)
    log.write("cli:root", "a.b")
    clock.shift(days=40)
    assert log.purge(30).expired == 1
    assert owners and set(owners) == {frozenset({KERNEL})}, "строка журнала действий — без имени владельца"
    assert sched.due() == {}, "строка журнала действий разбудила такт модуля"
