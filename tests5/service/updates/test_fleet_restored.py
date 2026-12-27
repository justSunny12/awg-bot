"""Было ли откату кого возвращать: хост встал на выпуск хода или начал вставать — о возможной потере сделанного за время
обновления сказано; отказ до установки ничего на хосте не менял, и предупреждение пугало бы зря.

Цена ошибки: администратор не узнаёт, что выданное за время обновления устройство пропало; либо каждый отказ скачивания
читается как потеря данных.
"""
from __future__ import annotations

import pytest

from ._make import NEWER, OLDER, VERSION, Gw, upd_ack

JOB = "updates.fleet"
PROGRESS = "evt_softwareUpdate_fleet_progress"


def _started(make, *gws: Gw):
    u = make(*gws)
    for tag in (OLDER, VERSION, NEWER):
        u.p.gh.add(tag)
    u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    return u


def _cancelled(u) -> tuple[bool, bool]:
    """(в записи хода, в слове итога)."""
    u.st.tick(JOB)
    run = u.api.run()
    assert run is not None and run.state == "rolled_back"
    [said] = [e for e in u.st.events.of(PROGRESS) if e.variant == "rolled_back"]
    return run.restored, said.fields.get("restored") is True


@pytest.mark.parametrize("state, code, begun", [
    ("refused", "digest", False), ("failed", "fetch", False), ("rolled_back", "silent", True), ("rolled_back", "not_applied", True)])
def test_the_answer_of_the_first_gateway_tells_whether_anything_was_installed(make, state, code, begun):
    u = _started(make, Gw(1))
    slot, cmd = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, slot, cmd, state, version=VERSION, why={"c": code})
    assert _cancelled(u) == (begun, begun)


def test_a_refusal_after_another_gateway_was_updated_is_a_return(make):
    u = _started(make, Gw(1), Gw(2))
    first, cmd = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, first, cmd, "done", version=NEWER)
    u.st.tick(JOB)
    second, cmd = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, second, cmd, "refused", version=VERSION, why={"c": "digest"})
    u.st.tick(JOB)
    [(slot, body)] = u.p.fleet.words("upd_revert")
    upd_ack(u.st, slot, body, "reverted", version=VERSION)
    assert _cancelled(u) == (True, True)


@pytest.mark.parametrize("lost, begun", [(1, True), (2, False)], ids=["mid-step", "before-any-step"])
def test_a_gateway_lost_is_a_return_only_if_someone_was_in_the_middle_of_a_step(make, lost, begun):
    u = make(Gw(1), Gw(2))
    for tag in (VERSION, NEWER):
        u.p.gh.add(tag)
    u.api.fleet_start("v" + NEWER)
    if begun:
        u.st.tick(JOB)
        assert u.p.fleet.words("upd")[-1][0] == lost
    u.p.fleet.gws[lost].online = False
    u.st.tick(JOB)
    u.st.clock.shift(minutes=15, seconds=1)
    assert _cancelled(u) == (begun, begun)
