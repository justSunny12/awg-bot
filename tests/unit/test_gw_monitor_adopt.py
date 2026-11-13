"""Отметка тревоги обвязки, оставленная выпуском 4.2.0, — приведение на первом такте монитора шлюза
(awgbot/agent/gw/mon/_adopt.py, зовёт `_alerts.monitor_tick`).

В 4.2.0 проверка выхода наружу входила в перечень неисправностей обвязки; теперь у неё своя серия.
Причины взведённой тревоги — по снимку последнего такта (`gw_status`).

Цена ошибки: тревога обвязки, взведённая одним выходом наружу, после обновления даёт отбой обвязки,
которая не ломалась; серия выхода наружу без «взведено» говорит о той же беде второй раз; снятая
настоящая тревога обвязки молчит об отбое, который правда; приведение на каждом старте снимает
отметки, поставленные уже нынешним кодом.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.gw.mon import _adopt
from awgbot.common import config
from awgbot.common.gwchan import gwchecks as gc
from awgbot.domain.gateway import GatewayServices, GwCheck
from awgbot.infra.db import Database
from awgbot.proto import events as ev
from tests import eventkit
from tests.unit.test_gw_monitor_events import _status

pytestmark = pytest.mark.unit

TICKS = 8                                          # больше любой серии такта по умолчанию (обвязка — 5, выход — 2)


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", 4242)


def _box(svc, monkeypatch) -> None:
    """Такты на здоровом шлюзе: всё прошло, выход наружу есть; политика Telegram и метки — без хоста."""
    monkeypatch.setattr(svc, "status", lambda: _status())
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: [])
    monkeypatch.setattr(svc, "tg_mark_ensure", lambda missing=None: 0)


@pytest.fixture()
def svc(tmp_path, monkeypatch):
    d = Database(tmp_path / "gw.db")
    d.init_schema()
    s = GatewayServices(d)
    _box(s, monkeypatch)
    return s


def _check(name: str, ok, group: str = "") -> dict:
    return {"name": name, "ok": ok, "detail": "DUMMY", "group": group, "off": False}


def _snapshot_420(*checks: dict) -> str:
    """Снимок такта в форме 4.2.0 (`GwStatus.to_json` тега: все поля датакласса, проверки — словарями)."""
    return json.dumps({
        "link_up": True, "handshake_age": 12.0, "rx": 1, "tx": 1, "checks": list(checks), "temp": 50.0,
        "throttled": {"raw": 0, "now": [], "ever": []}, "cpu": 3.0, "ram": 20.0, "ram_free_mb": 800,
        "ram_used_mb": 200, "ram_total_mb": 1000, "disk": 30.0, "disk_free_gb": 10.0, "disks": [], "smart": None,
        "uptime_seconds": 100, "hostname": "DUMMY", "server_name": "DUMMY", "module_version": "v",
        "srcversion": "s", "kernels_missing": [], "kernels_total": 3, "month_rx": 0, "month_tx": 0,
        "egress_ms": None, "egress_ok": False, "egress_src": "", "tg_missing": [], "mark_status": "confirmed",
        "lan": {}, "ssh": {}, "rsv": {}, "quo": {}, "ts": "2026-11-05T10:00:00+00:00"})


def _armed_420(db, snapshot: str | None) -> None:
    """Тревога обвязки взведена 4.2.0: серия плохих тактов дошла до порога, тревога доставлена."""
    db.set_state("gwst_hi_plumbing", "5")
    db.set_state("gwst_lo_plumbing", "0")
    db.set_state("gwst_armed_plumbing", "1")
    if snapshot is not None:
        db.set_state("gw_status", snapshot)


def _said(svc) -> list[str]:
    return [e.kind for e in eventkit.queued(svc)]


def _ticks(svc, n: int = TICKS) -> None:
    for _ in range(n):
        assert svc.monitor_tick() == []


def test_armed_by_the_egress_alone_is_dropped_quietly_and_the_egress_series_takes_it(svc):
    _armed_420(svc.db, _snapshot_420(_check(gc.CHECK_UNIT, True), _check(gc.CHECK_EGRESS, False),
                                     _check("DUMMY-lan", False, group="lan")))
    svc.monitor_tick()
    assert svc.db.get_state("gwst_armed_plumbing") == "0", "тревога обвязки из-за выхода наружу осталась"
    assert svc.db.get_state("gwst_armed_egress") == "1", "выход наружу скажет о той же беде второй раз"
    _ticks(svc)
    said = _said(svc)
    assert ev.evt_gateway_plumbing_restored not in said, "ложный отбой обвязки"
    assert ev.evt_gateway_plumbing_broken not in said and ev.evt_gateway_uplink_down not in said
    assert said.count(ev.evt_gateway_uplink_up) == 1, "выход наружу вернулся — его отбой правда"


def test_armed_by_another_check_stays_and_its_recovery_is_said(svc):
    _armed_420(svc.db, _snapshot_420(_check(gc.CHECK_UNIT, False), _check(gc.CHECK_EGRESS, False)))
    svc.monitor_tick()
    assert svc.db.get_state("gwst_armed_plumbing") == "1", "настоящая тревога обвязки снята"
    assert svc.db.get_state("gwst_armed_egress") in (None, "0"), "серии выхода наружу отметку не давали"
    _ticks(svc)
    assert _said(svc).count(ev.evt_gateway_plumbing_restored) == 1, "отбой настоящей тревоги не сказан"


@pytest.mark.parametrize("snapshot", [None, "{not json", json.dumps([1, 2])],
                         ids=["no-snapshot", "garbage", "not-a-record"])
def test_armed_without_visible_reasons_is_dropped_quietly(svc, snapshot):
    _armed_420(svc.db, snapshot)
    svc.monitor_tick()
    assert svc.db.get_state("gwst_armed_plumbing") == "0"
    assert (svc.db.get_state("gwst_hi_plumbing"), svc.db.get_state("gwst_lo_plumbing")) == ("0", "1"), \
        "плохие такты 4.2.0 засчитаны новой серии обвязки"
    assert svc.db.get_state("gwst_armed_egress") in (None, "0"), "выход наружу взведён без причины"
    _ticks(svc)
    assert _said(svc) == [], "приведение сказало что-то человеку"


def test_armed_with_every_check_passing_stays_and_its_recovery_is_said(svc):
    """Последний такт 4.2.0 уже прошёл целиком (и выход наружу есть): тревога была сказана, причина
    ушла — отбой правда, отметка остаётся и серия доводит его."""
    _armed_420(svc.db, _snapshot_420(_check(gc.CHECK_UNIT, True), _check(gc.CHECK_EGRESS, True)))
    svc.monitor_tick()
    assert svc.db.get_state("gwst_armed_plumbing") == "1", "тревога, чья причина ушла, снята без отбоя"
    assert svc.db.get_state("gwst_armed_egress") in (None, "0"), "выход наружу взведён без причины"
    _ticks(svc)
    said = _said(svc)
    assert said.count(ev.evt_gateway_plumbing_restored) == 1, "отбой сказанной тревоги не сказан"
    assert ev.evt_gateway_uplink_up not in said and ev.evt_gateway_plumbing_broken not in said


def test_dropped_harness_alarm_counts_a_real_breakage_anew(svc, monkeypatch):
    """Снятая отметка снимает и счётчики: настоящая неисправность взводится полной серией, а не
    первым же плохим тактом после обновления."""
    _armed_420(svc.db, None)
    broken = _status(checks=[GwCheck(gc.CHECK_UNIT, False, "DUMMY")])
    monkeypatch.setattr(svc, "status", lambda: broken)
    _ticks(svc, 4)
    assert ev.evt_gateway_plumbing_broken not in _said(svc), "тревога раньше своей серии"
    _ticks(svc, 1)
    assert _said(svc).count(ev.evt_gateway_plumbing_broken) == 1, "настоящая неисправность не взвелась заново"


def test_not_armed_changes_nothing_but_the_mark(svc):
    svc.monitor_tick()
    assert svc.db.get_state(_adopt.ADOPTED_KEY) == "1"
    assert svc.db.get_state("gwst_armed_plumbing") in (None, "0")
    assert svc.db.get_state("gwst_armed_egress") in (None, "0")
    _ticks(svc)
    assert _said(svc) == []


def test_a_later_start_does_not_adopt_again(svc):
    """Отметка «приведено» стоит — тревога обвязки, взведённая уже нынешним кодом, не снимается."""
    svc.monitor_tick()
    _armed_420(svc.db, _snapshot_420(_check(gc.CHECK_EGRESS, False)))
    again = GatewayServices(svc.db)                   # новый процесс над той же базой
    again.status, again.uplink_policy_heal, again.tg_mark_ensure = svc.status, svc.uplink_policy_heal, \
        svc.tg_mark_ensure
    again.monitor_tick()
    assert again.db.get_state("gwst_armed_plumbing") == "1", "повторное приведение сняло отметку"
    assert again.db.get_state("gwst_armed_egress") in (None, "0")


def test_the_mark_and_the_drop_roll_back_with_the_tick(svc, monkeypatch):
    """Приведение — в транзакции такта: упавший такт не оставляет «приведено» без снятой отметки
    (или наоборот)."""
    _armed_420(svc.db, _snapshot_420(_check(gc.CHECK_EGRESS, False)))

    def boom():
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(svc, "status", boom)
    with pytest.raises(RuntimeError):
        svc.monitor_tick()
    assert svc.db.get_state(_adopt.ADOPTED_KEY) is None
    assert svc.db.get_state("gwst_armed_plumbing") == "1"
