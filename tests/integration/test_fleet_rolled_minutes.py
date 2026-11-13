"""Откат сервера сторожем: срок в событии — окно, по которому решал установщик.

Уведомление пишет вернувшийся код, а окно решал установщик новой версии по
своей настройке: в метку отката он кладёт фактическое окно (`minutes`), и текст
называет его. Метка прежнего установщика поля не несёт — текст называет окно из
своих настроек, как прежде.

Цена ошибки: «не вышел на связь за 10 минут» при окне в 2 минуты — неправда в
чате и в причине отката набора.
"""
from __future__ import annotations

import json

import pytest

from awgbot.domain.selfupdate import marks
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel
from awgbot.proto import events as ev
from tests import eventkit

fleet = _fc.fleet
pytestmark = pytest.mark.integration

AT = "2026-11-11T11:02:30+03:00"


def _rolled(fleet, **extra) -> None:
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    fleet.s.fleet_server_act(fleet.tick())
    (fleet.tmp / "update-rolled-back").write_text(
        json.dumps({"version": "3.5.0", "prev": "3.4.0", "at": AT, **extra}), encoding="utf-8")


def _window(fleet) -> list:
    """Окно сторожа в ждущих событиях отката (секунды; слова «за N минут» — шаблон)."""
    return [e.fields["window"] for e in eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back)]


def test_the_notice_names_the_window_from_the_mark(fleet):
    _rolled(fleet, minutes=2)
    fleet.s.fleet_on_start()
    assert _window(fleet) == [120]
    assert _fc.said(fleet.run()["reason"]) == "обновлённый сервер AWG не вышел на связь за 2 минуты", fleet.run()


def test_a_repeat_after_an_undelivered_notice_keeps_the_window(fleet):
    _rolled(fleet, minutes=21)
    fleet.s.fleet_on_start()
    kept = json.loads((fleet.tmp / "update-rolled-back").read_text(encoding="utf-8"))
    assert kept["minutes"] == 21 and kept["taken"] is True
    [event] = eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back)
    assert eventkit.ack(fleet.s, event, "failed_network")
    assert [f.minutes for f in fleet.s.agent.fleet.rolled().facts] == [21], "повтор — с другим окном"
    fleet.s.fleet_on_start()
    assert _window(fleet) == [21 * 60]


@pytest.mark.parametrize("extra", [{}, {"minutes": "2"}, {"minutes": 0}, {"minutes": 600}, {"minutes": True}],
                         ids=["none", "string", "zero", "too-long", "bool"])
def test_a_mark_without_a_valid_window_names_the_own_setting(fleet, extra):
    """Метку писал прежний установщик (поля нет) или поле не по правилу окна — как прежде."""
    _rolled(fleet, **extra)
    fleet.s.fleet_on_start()
    assert _window(fleet) == [10 * 60]


@pytest.mark.parametrize("value, got", [(2, 2), (60, 60), (1, None), (61, None), ("5", None), (None, None)])
def test_the_window_of_the_mark_follows_the_rule_of_the_setting(value, got):
    assert marks.rolled_minutes({} if value is None else {"minutes": value}) == got
