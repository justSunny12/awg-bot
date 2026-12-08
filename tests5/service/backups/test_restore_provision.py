"""Обвязка доступа через шлюзы после восстановления на новый сервер и два маркера итога сразу.

Свойства: вход слияния просит развернуть обвязку, когда в результате линк обвязки задан, а на этом сервере его
нет (живой задан, в результате пусто или файла в раскладке нет — не просит); итог с просьбой — такт
`backups.restore_provision` после шага старта разворачивает её операцией модуля маршрутов один раз, без просьбы —
не зовёт, отказ развёртывания — не отказ такта; просьба — ключ состояния: переживает перезапуск агента до такта,
стоит (порт `routing.Provisioning` говорит «разворачивается»), пока такт не кончил, и снимается им по итогу —
удаче или отказу; в копию ключ не едет; окна переезда результата (интерфейсы роли `moving`) — в итоге слияния
рядом с линками слотов; оба маркера (прежнее восстановление, доведённое по журналу перед
новым, и итог нового) говорятся в порядке записи и убираются.

Цена ошибки: на новом сервере экран доступа через шлюзы говорит «самопроверка не прошла», пока администратор
не догадается развернуть обвязку руками; отказ нового запуска сказан раньше итога прежнего — человек думает, что
последним прошло восстановление.
"""
from __future__ import annotations

import json
import logging
import os
from types import SimpleNamespace

import pytest

from awgbot.agent.backups import build as backups_build
from awgbot.agent.backups import merging as bk
from awgbot.agent.backups.jobs import PROVISION
from awgbot.agent.backups.serves import Provisioning
from awgbot.agent.backups.starts import merge_of
from awgbot.agent.backups.store import PROVISION as KEY
from awgbot.agent.backups.model import RestoreFailed, RestoreMerge, RestoreReport
from awgbot.agent.kernel.conf import place
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.restore import provision_due, windows_of
from awgbot.proto import owners
from awgbot.agent.slots.model import GW_INTERFACE
from awgbot.proto.errors import ApiError

from tests5.kit.clock import FakeClock

from . import _make
from .test_starts import run_step

_KINDS = ("evt_backup_restore_failed", "evt_backup_restore_done")


class Routing:
    def __init__(self, refuse: bool) -> None:
        self.calls = 0
        self.refuse = refuse
        self.host: HostRefused | None = None          # отказ службы хоста вместо отказа операции
        self.during: list[bool] = []                 # стояла ли просьба, пока шло развёртывание
        self.asked: Provisioning | None = None

    def provision(self) -> None:
        self.calls += 1
        if self.asked is not None:
            self.during.append(self.asked.pending())
        if self.host is not None:
            raise self.host
        if self.refuse:
            raise ApiError("failed", {"why": "script"})


class OnlyProvision(Routing):
    """Модуль маршрутов, у которого такту позволено звать только развёртывание: любой другой вызов записан."""

    def __init__(self, refuse: bool) -> None:
        super().__init__(refuse)
        self.other: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: self.other.append(name)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    def make(refuse: bool = False, strict: bool = False):
        routing = (OnlyProvision if strict else Routing)(refuse)
        orig = _make.deps
        monkeypatch.setattr(_make, "deps", lambda w, d, c: {**orig(w, d, c), "routing": routing})
        return _make.Bk(tmp_path, monkeypatch), routing
    return make


def _merge(provision: bool = False) -> RestoreMerge:
    return RestoreMerge(line="clean", empty=True, created_at="2026-01-10 09:00", slots=[], lost=[],
                        provision=provision)


def _tick(b, built=None) -> None:
    jobs = [j for j in (built or b.st.built).jobs if j.name == PROVISION]
    assert jobs, f"у модуля нет такта {PROVISION}"
    jobs[0].run()


def test_a_restore_onto_a_new_server_provisions_the_gateway_access_once_after_start(rig):
    b, routing = rig()
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    _tick(b)
    assert routing.calls == 0, "обвязка развёрнута до шага старта"
    run_step(b)
    _tick(b)
    _tick(b)
    assert routing.calls == 1


@pytest.mark.parametrize("refuse", [False, True])
def test_without_the_ask_nothing_is_provisioned_and_a_refusal_does_not_fail_the_tick(rig, refuse):
    b, routing = rig(refuse)
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=refuse)))
    run_step(b)
    _tick(b)
    assert routing.calls == (1 if refuse else 0)


@pytest.mark.parametrize("first", ["restore-failed", "restore-done"])
def test_both_markers_are_told_in_the_order_they_were_written(rig, first):
    b, _ = rig()
    failed = b.marker("restore-failed", RestoreFailed(code="aborted", detail="DUMMY"))
    done = b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge()))
    older, newer = (failed, done) if first == "restore-failed" else (done, failed)
    os.utime(older, ns=(1_000_000_000, 1_000_000_000))
    os.utime(newer, ns=(2_000_000_000, 2_000_000_000))
    run_step(b)
    got = [k for k, _ in b.events.kinds() if k in _KINDS]
    assert got == (list(_KINDS) if first == "restore-failed" else list(reversed(_KINDS))), got
    assert not failed.exists() and not done.exists()


@pytest.mark.parametrize("refuse", [False, True])
def test_the_ask_stands_until_the_tick_ends_and_is_dropped_either_way(rig, refuse):
    b, routing = rig(refuse)
    asked = Provisioning(b.api)
    routing.asked = asked
    assert asked.pending() is False
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    assert asked.pending() is True, "просьба не легла до такта"
    _tick(b)
    assert routing.during == [True], "пока шло развёртывание, просьба уже была снята"
    assert asked.pending() is False and b.api._ctx.store.get(KEY) == ""
    _tick(b)
    assert routing.calls == 1


def test_a_restart_of_the_agent_before_the_tick_still_provisions(rig):
    b, routing = rig()
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    # новый процесс над той же базой: память модуля пуста, шаг старта маркера уже не видит
    again = backups_build.build(b.st.base, **_make.deps(b.w, b.data, FakeClock()))
    _tick(b, again)
    assert routing.calls == 1
    assert Provisioning(again.api).pending() is False


def test_the_ask_belongs_to_this_host_and_does_not_ride_in_a_copy():
    rec = owners.load().find_state(KEY, table="st_backups")
    assert rec is not None and rec.owner == "agent.backups" and rec.backup == "out"


def _with_ifaces(*pairs: tuple[str, str]):
    ifaces = [SimpleNamespace(name=n, role=r) for n, r in pairs]
    api = SimpleNamespace(ifaces=lambda: ifaces)
    return SimpleNamespace(of=lambda name: SimpleNamespace(api=api))


def test_the_windows_of_the_result_ride_in_the_outcome():
    assert windows_of(_with_ifaces(("awg0", "main"), ("awg1", "moving"))) == ["awg1"]
    assert windows_of(_with_ifaces(("awg0", "main"))) == []
    plan = SimpleNamespace(line="clean", empty=True, created_at="2026-01-10 09:00", slots=[], expired_now=0)
    doc = bk.outcome(plan, SimpleNamespace(lost=[]), [], windows=["awg1"])
    got = merge_of(json.loads(json.dumps(doc)))
    assert got is not None and got.windows == ["awg1"]
    doc.pop("windows")
    old = merge_of(doc)
    assert old is not None and old.windows == []


def _assembled(live: str | None):
    api = SimpleNamespace(base_link=lambda: live)
    return SimpleNamespace(of=lambda name: SimpleNamespace(api=api))


def _layout(value: str) -> dict[str, bytes]:
    name, inner = place(GW_INTERFACE)
    *head, last = inner.split(".")
    text = "".join(f"{'  ' * i}{h}:\n" for i, h in enumerate(head)) + f"{'  ' * len(head)}{last}: {value}\n"
    return {name: text.encode()}


@pytest.mark.parametrize("live, files, due", [
    (None, _layout("awg-gw"), True),
    ("awg-gw", _layout("awg-gw"), False),
    (None, _layout('""'), False),
    (None, {}, False),
])
def test_the_entry_asks_to_provision_only_when_the_result_brings_a_link_this_server_lacks(live, files, due):
    assert provision_due(_assembled(live), files) is due


def test_a_final_refusal_of_the_host_service_is_the_outcome_the_ask_is_dropped(rig, caplog):
    b, routing = rig()
    routing.host = HostRefused(HostRefusal(op="routing.provision", code="failed", why="script"))
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.backups"):
        _tick(b)
    assert [r.levelno for r in caplog.records if r.name == "awgbot.agent.backups"] == [logging.WARNING]
    assert Provisioning(b.api).pending() is False and b.api._ctx.store.get(KEY) == ""
    _tick(b)
    assert routing.calls == 1, "окончательный отказ развёртывается снова"


@pytest.mark.parametrize("code, why", [("busy", ""), ("unavailable", "absent"), ("unavailable", "connect")])
def test_a_temporary_refusal_of_the_host_service_fails_the_run_and_the_ask_stands(rig, code, why):
    b, routing = rig()
    routing.host = HostRefused(HostRefusal(op="routing.provision", code=code, why=why))
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    with pytest.raises(HostRefused):
        _tick(b)
    assert Provisioning(b.api).pending() is True, "просьба снята после временного отказа"
    routing.host = None
    _tick(b)
    assert routing.calls == 2 and Provisioning(b.api).pending() is False


@pytest.mark.parametrize("op, code, why", [
    ("route.provision", "unavailable", "closed"), ("route.provision", "unavailable", "io"),
    ("route.provision", "unavailable", "unsent"), ("route.provision", "timeout", ""),
])
def test_a_refusal_that_is_not_an_outcome_keeps_the_ask_and_the_run_is_repeated(rig, caplog, op, code, why):
    b, routing = rig()
    routing.host = HostRefused(HostRefusal(op=op, code=code, why=why))
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.backups"):
        with pytest.raises(HostRefused):
            _tick(b)
    assert [r for r in caplog.records if r.name == "awgbot.agent.backups"] == [], "исход не узнан, а сказано «не развёрнута»"
    assert Provisioning(b.api).pending() is True, "просьба снята, хотя исход развёртывания не узнан"
    routing.host = None
    _tick(b)
    assert routing.calls == 2 and Provisioning(b.api).pending() is False


@pytest.mark.parametrize("op, code, why", [("route.provision", "invalid", "shape"), ("route.provision", "invalid", "unknown"),
                                           ("route.provision", "unavailable", "scripts"), ("route.provision", "denied", "")])
def test_a_refusal_of_a_live_host_service_is_the_outcome(rig, caplog, op, code, why):
    b, routing = rig()
    routing.host = HostRefused(HostRefusal(op=op, code=code, why=why))
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.backups"):
        _tick(b)
    assert len([r for r in caplog.records if r.name == "awgbot.agent.backups"]) == 1, "итог не сказан одной строкой"
    assert Provisioning(b.api).pending() is False


def test_a_provision_already_going_drops_the_ask_without_saying_it_failed(rig, caplog):
    b, routing = rig()
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    busy = ApiError("busy", {"why": "job", "kind": "routeprov"})

    def provision() -> None:
        routing.calls += 1
        raise busy
    routing.provision = provision  # type: ignore[method-assign]
    with caplog.at_level(logging.INFO, logger="awgbot.agent.backups"):
        _tick(b)
    lines = [r for r in caplog.records if r.name == "awgbot.agent.backups"]
    assert [r.levelno for r in lines] == [logging.INFO], "идущее развёртывание названо неудачей"
    assert Provisioning(b.api).pending() is False, "просьба стоит, хотя развёртывание уже идёт"


@pytest.mark.parametrize("refuse", [False, True])
def test_the_tick_calls_only_the_provision_and_leaves_the_switch_alone(rig, refuse):
    b, routing = rig(refuse, strict=True)
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=_merge(provision=True)))
    run_step(b)
    _tick(b)
    assert routing.calls == 1
    assert routing.other == [], f"такт звал модуль маршрутов сверх развёртывания: {routing.other}"
