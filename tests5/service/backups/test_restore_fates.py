"""Судьбы слотов и ключи линков плана для слияния вне процесса агента.

Цена ошибки: слот, снятый и назначенный заново, слитый как «текущий из копии», приносит настройки прежнего шлюза
новому; ключи линков, потерянные файлом плана, дают при сверке «ключи сменились» и отказ восстановления,
которое человек уже подтвердил.
"""
from __future__ import annotations

import json

from awgbot.agent.backups import merging as bk
from awgbot.agent.backups._plantypes import Plan, SlotPlan


def _plan(*cases: tuple[int, str], line: str = "same") -> Plan:
    return Plan(line=line, slots=[SlotPlan(slot=n, case=c) for n, c in cases])


def test_each_case_of_a_slot_has_its_fate():
    p = _plan((1, "same"), (2, "rekeyed"), (3, "device"), (4, "twin"), (5, "added"), (6, "removed"), (7, "restored"),
              (8, "removed"), (8, "added"))
    assert bk.fates(p) == {1: "live", 2: "live", 3: "live", 4: "live", 5: "added", 6: "gone", 7: "copy", 8: "added"}


def test_the_link_keys_ride_the_plan_file_outside_the_signature():
    p = _plan((1, "same"))
    p.pubs = {"awg-gw1": ("DUMMY-gw", "DUMMY-srv")}
    back = Plan.from_dict(json.loads(json.dumps(p.to_dict())))
    assert back.pubs == {"awg-gw1": ("DUMMY-gw", "DUMMY-srv")}
    other = Plan.from_dict({**p.to_dict(), "pubs": {"awg-gw1": ["x", "y"]}})
    assert other.signature() == p.signature(), "ключи линков вошли в сверку плана"


def test_a_plan_file_without_or_with_broken_link_keys_reads_as_none():
    assert Plan.from_dict({"line": "same"}).pubs == {}
    assert Plan.from_dict({"line": "same", "pubs": ["x"]}).pubs == {}
    assert Plan.from_dict({"line": "same", "pubs": {"a": ["only-one"]}}).pubs == {}
