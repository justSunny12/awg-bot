"""Тревога обвязки на установке шлюза 4.2.0 после перехода схемы: первый такт монитора приводит её
отметку (awgbot/agent/gw/mon/_adopt.py) по снимку такта, который оставил 4.2.0.

База — набор `gateway_host` (tests/fixtures/db420); тревога обвязки и снимок дописаны в его
`server_state` до перехода — так, как их пишет монитор 4.2.0 (ключи `gwst_*_plumbing`,
`gw_status` в форме `GwStatus.to_json` тега).

Цена ошибки: ключи серий, потерянные переходом схемы, — приведению нечего читать, и ложный отбой
остаётся; прочитанные не из того места — снята настоящая тревога.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.gw.mon import _adopt
from awgbot.common import config
from awgbot.common.gwchan import gwchecks as gc
from awgbot.domain.gateway import GatewayServices
from awgbot.proto import events as ev
from tests import eventkit
from tests.unit import test_gw_monitor_adopt as unit

pytestmark = pytest.mark.integration

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "db420" / "gateway_host"


def _gateway_420(tmp_path, monkeypatch, failing: list[dict]):
    from tests.integration.test_migrate_420 import _migrated, _restore
    env = dict(line.split("=", 1) for line in (FIX / "env").read_text(encoding="utf-8").split())
    monkeypatch.setattr(config, "BOT_TOKEN", env["BOT_TOKEN"])
    monkeypatch.setattr(config, "ADMIN_ID", int(env["ADMIN_ID"]))
    path = _restore("gateway_host", tmp_path / "bot.db")
    con = sqlite3.connect(str(path))
    try:
        rows = {"gwst_hi_plumbing": "5", "gwst_lo_plumbing": "0", "gwst_armed_plumbing": "1",
                "gw_status": unit._snapshot_420(unit._check(gc.CHECK_UNIT, True), *failing)}
        con.executemany('INSERT OR REPLACE INTO "server_state" VALUES(?, ?)', list(rows.items()))
        con.commit()
    finally:
        con.close()
    db, _report = _migrated(path)
    svc = GatewayServices(db)
    unit._box(svc, monkeypatch)
    return db, svc


def test_a_4_2_0_harness_alarm_from_the_egress_alone_gives_no_false_recovery(tmp_path, monkeypatch):
    db, svc = _gateway_420(tmp_path, monkeypatch, [unit._check(gc.CHECK_EGRESS, False)])
    try:
        assert db.get_state("gwst_armed_plumbing") == "1", "переход схемы потерял отметку серии 4.2.0"
        assert db.get_state(_adopt.ADOPTED_KEY) is None
        unit._ticks(svc)
        assert db.get_state(_adopt.ADOPTED_KEY) == "1"
        assert db.get_state("gwst_armed_plumbing") == "0"
        said = unit._said(svc)
        assert ev.evt_gateway_plumbing_restored not in said, "ложный отбой обвязки после обновления"
        assert said.count(ev.evt_gateway_uplink_up) == 1
    finally:
        db.close()


def test_a_4_2_0_harness_alarm_of_its_own_keeps_its_recovery(tmp_path, monkeypatch):
    db, svc = _gateway_420(tmp_path, monkeypatch,
                           [unit._check(gc.CHECK_CHAINS, False), unit._check(gc.CHECK_EGRESS, False)])
    try:
        unit._ticks(svc)
        assert eventkit.queued(svc, ev.evt_gateway_plumbing_restored), "отбой настоящей тревоги обвязки не сказан"
        assert db.get_state("gwst_armed_egress") in (None, "0")
    finally:
        db.close()
