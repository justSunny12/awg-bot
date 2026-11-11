"""Живое сообщение хода после перезапуска сервера его шагом: сервер уже на
новой версии, а ход ждёт, пока шлюзы переподключатся к новому процессу (не
дольше LOST_AFTER_S). Строка сервера — по факту его шага («✅ Сервер AWG —
vX»), ожидание — строкой шлюза с причиной и сроком; сообщение перерисовывается,
когда новый процесс начал ждать (один раз, а не каждым тактом).

Цена ошибки: четверть часа «🟡 Сервер AWG — обновляется» у уже обновлённого
сервера — администратор думает, что обновление зависло на сервере, а причина
ожидания (шлюз без связи) видна только в журнале.
"""
from __future__ import annotations

import pytest

from awgbot.bot.texts import fleet as ft
from awgbot.domain.fleet import order as fleet_order
from awgbot.util import timeutil
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _fresh_notes(monkeypatch):
    monkeypatch.setattr(fleet_order, "_WAIT_NOTED", {})


def _restarted_waiting(fleet):
    """Шаг сервера до v3.5.0 сделан, новый процесс поднялся, шлюз 1 к нему ещё не переподключился."""
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1, "3.4.0")
    assert fleet.start("v3.5.0") == ""
    out = fleet.s.fleet_tick()
    assert out.server == "apply", out
    fleet.s.fleet_server_act(out)
    fleet.offline(1)
    fleet.server("3.5.0")
    fleet.mp.setattr(fleet_order, "_STARTED", timeutil.now())
    fleet_order._WAIT_NOTED.clear()                   # память причины — у процесса: новый начинает с пустой
    return fleet.s.fleet_tick()


def test_the_new_process_redraws_the_message_once_when_it_starts_waiting(fleet):
    out = _restarted_waiting(fleet)
    assert out.live, "новый процесс ждёт шлюзы, а сообщение хода не перерисовано"
    assert not fleet.s.fleet_tick().live, "перерисовка на каждом такте ожидания"


def test_the_server_line_is_the_fact_and_the_gateway_line_names_the_wait(fleet):
    _restarted_waiting(fleet)
    plan = fleet.s.fleet_run_plan()
    until = plan["expect"]["until"]
    assert plan["expect"]["slots"] == [1] and until, plan["expect"]
    want_until = timeutil.to_iso(timeutil.shift(fleet_order._STARTED, fleet_order.LOST_AFTER_S))
    assert abs(timeutil.parse_iso(until).timestamp() - timeutil.parse_iso(want_until).timestamp()) < 2, until
    text = ft.fleet_live(plan)
    assert "✅ Сервер AWG — v3.5.0" in text and "Сервер AWG — обновляется" not in text, text
    assert f"🟡 «Шлюз 1» — ждёт связи со шлюзом — до {timeutil.iso_clock(until)}" in text, text


def test_the_gateway_back_online_drops_the_wait_line(fleet):
    _restarted_waiting(fleet)
    fleet.online(1, "3.4.0")
    plan = fleet.s.fleet_run_plan()
    assert plan["expect"] == {}
    assert "ждёт связи со шлюзом" not in ft.fleet_live(plan)
