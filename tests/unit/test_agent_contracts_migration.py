"""Договор модуля migration: каждая операция переносима проводом, переезд ведёт только
администратор, шаги для соседних модулей и такта закрыты с провода.

Цена ошибки: включение или завершение переезда, открытое пользователю, — чужие
устройства перестают работать по его нажатию; двойник или отметка перезапуска с
провода — устройство на втором интерфейсе без выдачи и потерянное слово о
перезапуске; тип, который кодек не переносит, — договор нельзя вынести за процесс.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent.access.policy import ADMINS, POLICY
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration import model as mm
from awgbot.proto import codec
from awgbot.proto.codec import MethodCodec
from awgbot.proto.ops import kind_of, ops_of

pytestmark = pytest.mark.unit

OWN = {"migration.watch", "migration.greeting", "migration.birth_twin", "migration.restart_done"}
READS = {"migration.state", "migration.progress", "migration.pending", "migration.overview",
         "migration.profile_devices", "migration.profile_progress", "migration.start_preview",
         "migration.finish_preview", "migration.moved_devices", "migration.orphans", "migration.orphan_names",
         "migration.greeting"}


def _ops() -> dict[str, typing.Callable[..., object]]:
    return {f"migration.{name}": fn for name, fn in ops_of(migration_api.Api, "migration").items()}


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner="migration")


def test_every_operation_has_a_policy_record_and_no_record_is_left_without_an_operation():
    named = {n for n in POLICY if n.startswith("migration.")}
    assert named == set(_ops()), sorted(named ^ set(_ops()))


@pytest.mark.parametrize("name", sorted(set(_ops()) - OWN))
def test_the_migration_is_for_the_administrator_only(name):
    rule = POLICY[name]
    assert rule.roles == ADMINS and not rule.anyone and not rule.unclaimed, name


@pytest.mark.parametrize("name", sorted(OWN))
def test_the_steps_for_the_neighbours_are_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name


def test_the_reads_and_the_actions_are_told_apart():
    assert {n for n, fn in _ops().items() if kind_of(fn) == "read"} == READS


def test_the_answers_make_a_round_trip():
    progress = mm.Progress(profiles_done=1, profiles_total=2, devices_done=3, devices_total=4, complete=False)
    samples = [
        mm.MigrationState(stage="running", blocked="generation", generation=2, restart="awg1"),
        mm.MigrationState(stage="off", blocked=None),
        progress,
        mm.DeviceName(profile="DUMMY", device="DUMMY"),
        mm.ProfileProgress(moved=1, live=2, visible=3),
        mm.Overview(port=mm.Change(was="443", now="8443"), subnet=None, generation=None,
                    rows=[mm.ProfileRow(profile=1, moved=1, live=2)]),
        mm.DeviceRow(device=5, moved=True, seen=0),
        mm.StartPreview(profiles=2, devices=4, create=4),
        mm.FinishPreview(pairs=3, dropped=[mm.DeviceName(profile="DUMMY", device="DUMMY")], twinless=[]),
        mm.Prepared(interface="awg1", port=8443, subnet_prefix="10.9.2"),
        mm.Started(started=False, born=0, already=0, devices=0, profiles=0,
                   failed=[mm.DeviceName(profile="?", device="DUMMY")]),
        mm.Finished(pairs=3, dropped=[], failed=[mm.DeviceName(profile="DUMMY", device="DUMMY")]),
        mm.WatchFacts(moved=[mm.Moved(profile=1, device="DUMMY")], ready=progress),
    ]
    for sample in samples:
        assert codec.decode(type(sample), codec.encode(type(sample), sample)) == sample, sample


@pytest.mark.parametrize("wire", [
    {"stage": "paused", "blocked": None},                # такой стадии нет
    {"stage": "off", "blocked": "busy"},                 # и такой причины
    {"stage": "off", "blocked": None, "why": "x"},       # лишнее поле
])
def test_a_state_out_of_form_is_refused(wire):
    from awgbot.proto.errors import ApiError
    with pytest.raises(ApiError):
        codec.decode(mm.MigrationState, wire)
