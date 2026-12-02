"""Чтения всего переданного профилю (`devices.held`, `traffic.of_held`) — правилами договора через диспетчер:
держатель читает своё, владелец — своё, администратор — любое; причин на переданных отдельным чтением нет.

Цена ошибки: держатель без своего профиля не видит переданного одним чтением (главная собирается поштучно) —
или читает чужие переданные устройства и их расход.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from awgbot.agent.access.model import HeldRef, table
from awgbot.agent.access.needs import Seen
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from tests5.people.access._make import Ports, access_stand, guard

HOLDER = "telegram:600"          # держатель без своего профиля: профиль-держатель 60, владелец 80
OWNER = "telegram:500"           # владелец профиля 50, сам ничего не держит
LENDER = "telegram:800"          # владелец профиля 80, передавший устройство 41
ADMIN = "telegram:100"
READS = ("devices.held", "traffic.of_held")


@dataclass(frozen=True)
class _Op:
    name: str


@pytest.fixture
def g(tmp_path):
    ports = Ports()
    people = {"100": Seen(participant=1, roles=["admin"], name=""), "500": Seen(participant=5, roles=[], name=""),
              "600": Seen(participant=6, roles=[], name=""), "800": Seen(participant=8, roles=[], name="")}
    ports.actors.answer_with("of_actor", lambda provider, subject: people.get(subject))
    ports.actors.answer("unclaimed", False)
    profiles = {1: (None, None, ""), 5: (50, None, ""), 6: (None, 60, ""), 8: (80, None, "")}
    ports.owners.answer_with("profile_of", lambda participant: profiles[participant])
    ports.owners.answer_with("held", lambda holder: {60: [HeldRef(device=41, owner=80)]}.get(holder, []))
    ports.owners.answer_with("device_owners", lambda device: {41: (80, 60)}.get(device, (None, None)))
    rules = table({"devices": devices_api.Api, "traffic": traffic_api.Api, "blocks": blocks_api.Api})
    st, _ = access_stand(tmp_path, rules=rules, ports=ports)
    return guard(st)


def _read(g, actor: str, op: str, holder: int) -> None:
    session = Session("bot")
    g.authorize(session, actor, _Op(op))
    g.authorize_args(session, actor, _Op(op), {"holder": holder})


def _why(g, actor: str, op: str, holder: int) -> tuple[str, object]:
    with pytest.raises(ApiError) as e:
        _read(g, actor, op, holder)
    return e.value.name, e.value.data.get("why")


@pytest.mark.parametrize("op", READS)
def test_the_holder_reads_his_own_held_devices_and_not_anyone_elses(g, op):
    _read(g, HOLDER, op, 60)
    for other in (50, 80):
        assert _why(g, HOLDER, op, other) == ("denied", "owner"), f"{op}: держатель прочёл чужой номер {other}"


@pytest.mark.parametrize("op", READS)
def test_the_owner_reads_by_his_own_profile_and_the_admin_reads_any(g, op):
    _read(g, OWNER, op, 50)
    assert _why(g, OWNER, op, 60) == ("denied", "owner")
    assert _why(g, LENDER, op, 60) == ("denied", "owner"), f"{op}: передавший читает как держатель"
    for holder in (50, 60, 80):
        _read(g, ADMIN, op, holder)


def test_there_is_no_read_of_reasons_on_held_devices():
    assert "held" not in ops_of(blocks_api.Api, "blocks")
    assert "held" not in blocks_api.SERVED["server"]
