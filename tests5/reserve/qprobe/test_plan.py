"""Подсети сервера, пересекающие блок зондов кворума.

Цена ошибки: подсеть пользователей или зоны легла на блок зондов, а кворум включён — пробы уходят не тем узлам;
источник, который не ответил, роняет всё чтение, и автомат лидера встаёт; пересечение названо дважды или не той сетью.
"""
from __future__ import annotations

import logging
from typing import Any

import pytest

from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.reserve.model import SETTINGS, ZONE_CIDR, ZONE_POOL, ZONE_RF_CIDR, ZONE_TG_CIDR
from awgbot.agent.reserve.quorum.probe_plan import Plan
from awgbot.agent.slots import api as slots_api
from tests5.kit import DictConf, fake

MAIN = Iface(name="awg0", role="main", subnet="10.8.1.0/24", port=51820, declared=None)
MOVING = Iface(name="awg1", role="moving", subnet="10.8.2.0/24", port=51821, declared=None)
ZONE = (ZONE_POOL, ZONE_CIDR, ZONE_RF_CIDR, ZONE_TG_CIDR)
LOGGER = "awgbot.agent.reserve"


class Values:
    """Настройки, отдающие значения как есть — и не по форме, и отказом (проверяющие настройки таких не примут)."""

    def __init__(self, values: dict[str, Any], broken: tuple[str, ...] = ()) -> None:
        self.values = values
        self.broken = broken

    def get(self, decl: Any) -> Any:
        if decl.key in self.broken:
            raise RuntimeError("DUMMY")
        return self.values.get(decl.key, decl.default)


def _plan(*ifaces: Iface, settings: Any = None, lan: str | None = None) -> tuple[Plan, Any, Any]:
    peers = fake(peers_api.Api)
    peers.answer("ifaces", list(ifaces or (MAIN,)))
    slots = fake(slots_api.Api)
    slots.answer("lan_space", lan)
    conf = settings if isinstance(settings, Values) else DictConf(SETTINGS, settings or {})
    return Plan(peers, slots, conf), peers, slots


def _with(iface: Iface, subnet: str) -> Iface:
    return Iface(name=iface.name, role=iface.role, subnet=subnet, port=iface.port, declared=iface.declared)


# ── источники ────────────────────────────────────────────────────────────────

def test_nothing_overlaps_with_the_default_settings():
    plan, peers, slots = _plan(MAIN, MOVING, lan="10.77.0.0/16")
    assert plan() == ()
    assert (peers.ops(), slots.ops()) == (["ifaces"], ["lan_space"])


def test_the_user_subnet_of_the_main_interface_is_an_overlap():
    plan, _, _ = _plan(_with(MAIN, "169.254.88.0/25"))
    assert plan() == ("169.254.88.0/25",)


def test_the_user_subnet_of_the_moving_interface_is_an_overlap():
    plan, _, _ = _plan(MAIN, _with(MOVING, "169.254.88.128/25"))
    assert plan() == ("169.254.88.128/25",)


@pytest.mark.parametrize("decl", ZONE, ids=[d.key for d in ZONE])
def test_each_zone_setting_is_an_overlap(decl):
    plan, _, _ = _plan(settings={decl.key: "169.254.88.128/30"})
    assert plan() == ("169.254.88.128/30",)


@pytest.mark.parametrize("lan", ["169.254.0.0/16", "169.254.88.192/26"], ids=["wider", "inside"])
def test_the_lan_space_wider_than_the_block_and_inside_it_is_an_overlap(lan):
    plan, _, _ = _plan(lan=lan)
    assert plan() == (lan,)


def test_no_lan_space_is_no_overlap():
    plan, _, slots = _plan(lan=None)
    assert plan() == ()
    assert slots.ops() == ["lan_space"]


def test_overlaps_come_in_the_order_of_sources_without_repeats():
    plan, _, _ = _plan(_with(MAIN, "169.254.88.0/26"), _with(MOVING, "169.254.88.64/26"),
                       settings={ZONE_POOL.key: "169.254.0.0/16", ZONE_CIDR.key: "169.254.88.0/26",
                                 ZONE_RF_CIDR.key: "169.254.88.128/30", ZONE_TG_CIDR.key: "169.254.88.132/30"},
                       lan="169.254.88.64/26")
    assert plan() == ("169.254.88.0/26", "169.254.88.64/26", "169.254.0.0/16", "169.254.88.128/30",
                      "169.254.88.132/30")


# ── источник не ответил ──────────────────────────────────────────────────────

def test_interfaces_that_cannot_be_read_do_not_hide_the_other_sources():
    plan, peers, _ = _plan(settings={ZONE_POOL.key: "169.254.88.0/24"}, lan="169.254.88.192/26")
    peers.reset("ifaces").raises("ifaces", RuntimeError("DUMMY"))
    assert plan() == ("169.254.88.0/24", "169.254.88.192/26")


def test_a_lan_space_that_cannot_be_read_does_not_hide_the_other_sources():
    plan, _, slots = _plan(_with(MAIN, "169.254.88.0/25"), settings={ZONE_TG_CIDR.key: "169.254.88.128/30"})
    slots.reset("lan_space").refuse("lan_space", "unavailable", {"why": "DUMMY"})
    assert plan() == ("169.254.88.0/25", "169.254.88.128/30")


def test_a_setting_that_cannot_be_read_does_not_hide_the_other_sources():
    conf = Values({ZONE_POOL.key: "169.254.88.0/26", ZONE_RF_CIDR.key: "169.254.88.64/26"}, broken=(ZONE_POOL.key,))
    plan, _, _ = _plan(_with(MAIN, "169.254.88.128/25"), settings=conf, lan="169.254.88.192/26")
    assert plan() == ("169.254.88.128/25", "169.254.88.64/26", "169.254.88.192/26")


# ── отказ источника — строкой журнала, раз на эпизод ─────────────────────────

@pytest.fixture
def said(caplog: pytest.LogCaptureFixture):
    """Строки журнала об источниках, которые не ответили: аргументы после кода."""
    caplog.set_level(logging.INFO, logger=LOGGER)

    def lines() -> list[tuple[object, ...]]:
        return [tuple(r.args[1:]) for r in caplog.records
                if r.name == LOGGER and isinstance(r.args, tuple) and r.args and r.args[0] == "probe_plan_src"]
    return lines


def test_a_source_that_keeps_failing_is_journaled_once(said):
    conf = Values({ZONE_RF_CIDR.key: "169.254.88.64/26"}, broken=(ZONE_POOL.key,))
    plan, _, _ = _plan(settings=conf, lan="169.254.88.192/26")
    for _ in range(3):
        assert plan() == ("169.254.88.64/26", "169.254.88.192/26")
    assert said() == [(ZONE_POOL.key, "RuntimeError")]


def test_a_source_that_answered_and_failed_again_is_journaled_again(said):
    conf = Values({ZONE_POOL.key: "169.254.88.0/26"}, broken=(ZONE_POOL.key,))
    plan, _, _ = _plan(settings=conf)
    assert plan() == () and plan() == ()
    conf.broken = ()
    assert plan() == ("169.254.88.0/26",)
    assert said() == [(ZONE_POOL.key, "RuntimeError")]
    conf.broken = (ZONE_POOL.key,)
    assert plan() == () and plan() == ()
    assert said() == [(ZONE_POOL.key, "RuntimeError")] * 2


def test_each_failing_source_is_journaled_by_its_own_name(said):
    conf = Values({ZONE_CIDR.key: "169.254.88.0/26"}, broken=(ZONE_TG_CIDR.key,))
    plan, peers, slots = _plan(settings=conf, lan="169.254.88.192/26")
    peers.reset("ifaces").raises("ifaces", KeyError("DUMMY"))
    slots.reset("lan_space").refuse("lan_space", "unavailable", {"why": "DUMMY"})
    assert plan() == ("169.254.88.0/26",)
    assert plan() == ("169.254.88.0/26",)
    assert said() == [("ifaces", "KeyError"), (ZONE_TG_CIDR.key, "RuntimeError"), ("lan_space", "ApiError")]


def test_a_failure_of_one_source_does_not_end_the_episode_of_another(said):
    conf = Values({}, broken=(ZONE_POOL.key,))
    plan, peers, _ = _plan(settings=conf)
    assert plan() == ()
    peers.reset("ifaces").raises("ifaces", RuntimeError("DUMMY"))
    assert plan() == ()
    peers.reset("ifaces").answer("ifaces", [_with(MAIN, "169.254.88.0/25")])
    assert plan() == ("169.254.88.0/25",)
    assert said() == [(ZONE_POOL.key, "RuntimeError"), ("ifaces", "RuntimeError")]


def test_a_journal_line_carries_no_text_of_the_failure(caplog: pytest.LogCaptureFixture, said):
    conf = Values({}, broken=(ZONE_POOL.key,))
    plan, _, _ = _plan(settings=conf)
    assert plan() == ()
    assert said() and all("DUMMY" not in r.getMessage() for r in caplog.records if r.name == LOGGER)


# ── значение не по форме ─────────────────────────────────────────────────────

def test_values_out_of_form_are_skipped(said):
    conf = Values({ZONE_POOL.key: "DUMMY", ZONE_CIDR.key: "", ZONE_RF_CIDR.key: 2852018176,
                   ZONE_TG_CIDR.key: "fe80::/10"})
    plan, _, _ = _plan(settings=conf, lan="169.254.88.192/26")
    assert plan() == ("169.254.88.192/26",)
    assert said() == [], "значение не по форме — не отказ источника"


def test_a_value_with_host_bits_is_named_by_its_network():
    conf = Values({ZONE_POOL.key: "169.254.88.9/24"})
    plan, _, _ = _plan(settings=conf)
    assert plan() == ("169.254.88.0/24",)


def test_a_value_padded_with_spaces_is_still_an_overlap() -> None:
    conf = Values({ZONE_POOL.key: " 169.254.88.0/24 "})
    plan, _, _ = _plan(settings=conf)
    assert plan() == ("169.254.88.0/24",), "пересечение пропущено из-за пробелов вокруг значения"


def test_the_zone_settings_come_in_their_own_order() -> None:
    conf = Values({ZONE_TG_CIDR.key: "169.254.88.12/30", ZONE_RF_CIDR.key: "169.254.88.8/30",
                   ZONE_CIDR.key: "169.254.88.4/30", ZONE_POOL.key: "169.254.88.0/30"})
    plan, _, _ = _plan(settings=conf)
    assert plan() == ("169.254.88.0/30", "169.254.88.4/30", "169.254.88.8/30", "169.254.88.12/30")
