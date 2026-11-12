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

pytestmark = pytest.mark.unit


class _Hooks:
    def __init__(self) -> None:
        self.seen: dict[str, tuple[object, str]] = {}

    def link_ok(self, st) -> bool:
        return True

    def _rf_note(self, text: str) -> str:
        return ""

    def _streak_alert(self, key, bad, streak, bad_text, ok_text, **kw):
        self.seen[key] = (bad, bad_text)
        return []


class _Settings:
    def get_int(self, key, default=0):
        return default

    def get_bool(self, key, default=False):
        return default


def _tick(checks, egress_ok):
    hooks = _Hooks()
    mon = SimpleNamespace(p=SimpleNamespace(hooks=hooks, settings=_Settings(), mem={}))
    st = SimpleNamespace(egress_ok=egress_ok, checks=checks, lan={}, kernels_missing=[], throttled=None, temp=None,
                         cpu=None, ram=None, disk=None)
    _alerts.tick_alerts(mon, st, 5)
    return hooks.seen


def _check(name: str, ok, group: str = "core"):
    return SimpleNamespace(name=name, ok=ok, group=group, detail="DUMMY")


def test_a_dead_egress_alone_is_the_egress_alarm_only():
    seen = _tick([_check(gc.CHECK_EGRESS, False)], egress_ok=False)
    assert seen["egress"][0] is True
    assert seen["plumbing"][0] is False, "та же причина второй тревогой"


def test_another_broken_check_still_raises_the_harness_alarm_without_the_egress_line():
    other = next(n for n in (gc.CHECK_UNIT, gc.CHECK_CHAINS) if n != gc.CHECK_EGRESS)
    seen = _tick([_check(gc.CHECK_EGRESS, False), _check(other, False)], egress_ok=False)
    bad, text = seen["plumbing"]
    assert bad is True and other in text and gc.CHECK_EGRESS not in text
    assert seen["egress"][0] is True


def test_a_live_egress_changes_nothing():
    other = gc.CHECK_UNIT
    seen = _tick([_check(gc.CHECK_EGRESS, True), _check(other, False)], egress_ok=True)
    assert seen["plumbing"][0] is True and seen["egress"][0] is False
