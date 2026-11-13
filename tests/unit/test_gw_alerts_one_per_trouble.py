"""Монитор шлюза: одна беда — одна тревога (awgbot/agent/gw/mon/_alerts.py `tick_alerts`).

У выхода наружу своя тревога со своим коротким стриком. Его же проверка стоит в перечне проверок
обвязки — и тревога обвязки называла ту же причину вторым сообщением.

Цена ошибки: администратор получает два сообщения об одном (у шлюза без бота — два письма подряд);
проверка обвязки, выпавшая из тревоги целиком, — молчание о настоящей неисправности.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.gw.mon import _alerts
from awgbot.common.gwchan import gwchecks as gc
from awgbot.domain.gateway.agentports_mon import Alerts
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.unit


class _Hooks:
    def link_ok(self, st) -> bool:
        return True

    def _rf_note(self, text: str) -> str:
        return ""

    def _streak_alert(self, key, bad, streak, bad_text, ok_text, **kw):
        return []


class _Settings:
    def get_int(self, key, default=0):
        return 1 if key.endswith("_streak") else default     # тревога — на первом же плохом замере

    def get_bool(self, key, default=False):
        return default


class _Db(dict):
    def get_state(self, key):
        return self.get(key)

    def set_state(self, key, value):
        self[key] = value


def _tick(tmp_path, checks, egress_ok):
    """Один такт: (счётчики серий в состоянии, выпущенные события)."""
    db, events = _Db(), eventkit.queue_at(tmp_path / "ev.db")
    mon = SimpleNamespace(p=SimpleNamespace(hooks=_Hooks(), settings=_Settings(), mem={}, db=db, alerts=Alerts(None)),
                          events=events)
    st = SimpleNamespace(egress_ok=egress_ok, checks=checks, lan={}, kernels_missing=[], throttled=None, temp=None,
                         cpu=None, ram=None, disk=None)
    _alerts.tick_alerts(mon, st, 1)
    return db, {e.kind: e for e in eventkit.take(events)}


def _bad(db, key: str) -> bool:
    """Замер серии этого такта: плохой — счётчик плохих, хороший — счётчик хороших."""
    assert db.get(f"gwst_hi_{key}") in ("0", "1"), f"серия {key} не считалась"
    return db[f"gwst_hi_{key}"] == "1"


def _check(name: str, ok, group: str = "core"):
    return SimpleNamespace(name=name, ok=ok, group=group, detail="DUMMY")


def test_a_dead_egress_alone_is_the_egress_alarm_only(tmp_path):
    db, said = _tick(tmp_path, [_check(gc.CHECK_EGRESS, False)], egress_ok=False)
    assert _bad(db, "egress") is True and ev.evt_gateway_uplink_down in said
    assert _bad(db, "plumbing") is False, "та же причина второй тревогой"
    assert ev.evt_gateway_plumbing_broken not in said


def test_another_broken_check_still_raises_the_harness_alarm_without_the_egress_line(tmp_path):
    other = next(n for n in (gc.CHECK_UNIT, gc.CHECK_CHAINS) if n != gc.CHECK_EGRESS)
    db, said = _tick(tmp_path, [_check(gc.CHECK_EGRESS, False), _check(other, False)], egress_ok=False)
    assert _bad(db, "plumbing") is True
    lines = said[ev.evt_gateway_plumbing_broken].fields["checks"]
    assert any(other in line for line in lines) and not any(gc.CHECK_EGRESS in line for line in lines)
    assert _bad(db, "egress") is True


def test_a_live_egress_changes_nothing(tmp_path):
    other = gc.CHECK_UNIT
    db, said = _tick(tmp_path, [_check(gc.CHECK_EGRESS, True), _check(other, False)], egress_ok=True)
    assert _bad(db, "plumbing") is True and _bad(db, "egress") is False
    assert ev.evt_gateway_uplink_down not in said
