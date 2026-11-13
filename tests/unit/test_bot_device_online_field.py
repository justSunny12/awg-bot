"""Значок устройства и «в сети» на экранах бота — полем чтения агента, а не своим счётом.

- вид устройства несёт `online` из ответа `traffic` как есть; расхода нет — не на связи;
- значок, строка «В сети / Был в сети …», карточка устройства в слоте шлюза показывают поле: свежее
  рукопожатие при `online=False` — не на связи, давнее при `online=True` — на связи;
- запись прежнего слоя (устройство прямо из базы, поля нет) — правилом прежнего слоя, как раньше;
- правило прежнего слоя и правило агента отвечают одинаково на границах порога, и порог у обоих —
  одна настройка.

Цена ошибки: экран, считающий «на связи» сам, расходится с агентом при смене порога; два правила с
разной границей — значок в списке и строка на карточке говорят разное.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from awgbot.agent.devices.model import Device
from awgbot.agent.traffic import _poll
from awgbot.agent.traffic.model import DeviceUsage, Online
from awgbot.bot import texts
from awgbot.bot.screens import counters, devices
from awgbot.bot.texts.fmt import device_online
from awgbot.common import settings
from awgbot.domain.services import agentports_traffic
from awgbot.util import handshake, timeutil
from tests.fakeagent import fill

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
TS = int(NOW.timestamp())


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(timeutil, "now", lambda: NOW)


def _moment(age: int) -> str:
    return datetime.fromtimestamp(TS - age, timezone.utc).isoformat()


def _view(*, age: int | None, online: bool, **device):
    use = fill(DeviceUsage, device=7, last_handshake=None if age is None else _moment(age), online=online)
    return devices.view(fill(Device, id=7, profile=3, name="Phone", blocked=[], **device), use)


# ── вид несёт поле ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("online", [True, False])
def test_the_view_takes_the_field_from_the_answer_as_is(online):
    assert _view(age=10, online=online).online is online
    assert _view(age=10 ** 6, online=online).online is online


def test_a_view_without_usage_is_not_online():
    got = devices.view(fill(Device, id=7, profile=3, name="Phone", blocked=[]))
    assert (got.online, got.last_handshake) == (False, None)


async def test_a_row_of_the_online_list_takes_its_own_field(monkeypatch):
    async def online():
        return [Online(device=7, profile=3, last_handshake=_moment(10), online=False),
                Online(device=8, profile=3, last_handshake=_moment(10 ** 6), online=True)]

    async def reads(_agent, _calls):
        return [fill(Device, id=7, profile=3, name="A", blocked=[]),
                fill(Device, id=8, profile=3, name="B", blocked=[]), None]

    monkeypatch.setattr(counters, "reads", reads)
    agent = NS(traffic=NS(online=online), devices=NS(get=NS(call=lambda d: d)), users=NS(get=NS(call=lambda p: p)))
    rows = await counters.online_rows(agent)
    assert [(r.name, r.online, texts.device_state(r, for_admin=True)) for r, _p in rows] == [
        ("A", False, "🔴"), ("B", True, "🟢")]


# ── экран показывает поле ───────────────────────────────────────────────────

def test_the_dot_shows_the_field_not_the_age_of_the_handshake():
    assert texts.device_state(_view(age=10, online=False)) == "🔴"
    assert texts.device_state(_view(age=10 ** 6, online=True)) == "🟢"
    assert texts.device_state(_view(age=None, online=True), for_admin=True) == "🟢"


def test_the_admin_card_says_in_the_net_by_the_field():
    fresh_but_off = texts.admin_device_card(_view(age=120, online=False), None)
    old_but_on = texts.admin_device_card(_view(age=10 ** 6, online=True), None)
    assert "Был в сети 2 мин назад" in fresh_but_off and "В сети ·" not in fresh_but_off
    assert "В сети ·" in old_but_on and "Был в сети" not in old_but_on


def test_the_user_card_says_just_now_by_the_field():
    assert "Был в сети только что" in texts.device_card_own(_view(age=10 ** 5, online=True), 0)
    assert "Был в сети 2 мин назад" in texts.device_card_own(_view(age=120, online=False), 0)


def test_the_gateway_device_card_says_online_by_the_field():
    on = NS(name="Gw", address="192.0.2.9", last_handshake=TS - 10 ** 6, online=True,
            traffic_rx_month=0, traffic_tx_month=0)
    off = NS(name="Gw", address="192.0.2.9", last_handshake=TS - 10, online=False,
             traffic_rx_month=0, traffic_tx_month=0)
    never = NS(name="Gw", address="192.0.2.9", last_handshake=None, online=False,
               traffic_rx_month=0, traffic_tx_month=0)
    assert "🟢 онлайн" in texts.gateway_device_card(on)
    assert "🔴 офлайн · последнее подключение: " in texts.gateway_device_card(off)
    assert "только что" not in texts.gateway_device_card(off)
    assert "🔴 ещё не подключалось" in texts.gateway_device_card(never)


# ── запись прежнего слоя и одно значение ────────────────────────────────────

def test_a_legacy_record_without_the_field_goes_by_the_legacy_rule():
    limit = settings.get_int("app.online_handshake_seconds", 300)
    assert device_online(NS(last_handshake=TS - limit)) is True
    assert device_online(NS(last_handshake=TS - limit - 1)) is False
    assert device_online(NS(last_handshake=None)) is False
    assert texts.device_state(NS(last_handshake=TS - 5, block_reason=0)) == "🟢"


@pytest.mark.parametrize("limit", [30, 300, 900])
def test_the_legacy_rule_and_the_agent_rule_agree_at_every_edge(limit):
    for hs in (None, 0, TS + 1, TS, TS - 1, TS - limit + 1, TS - limit, TS - limit - 1, TS - 10 * limit):
        assert handshake.is_online(hs, NOW, threshold=limit) is _poll.on_air(hs, NOW.timestamp(), limit), hs


def test_both_rules_read_one_setting(monkeypatch):
    real = settings.get_int
    monkeypatch.setattr(settings, "get_int",
                        lambda key, default=0: 77 if key == "app.online_handshake_seconds" else real(key, default))
    assert agentports_traffic.conf().online_seconds == 77
    assert handshake.is_online(TS - 77, NOW) is True and handshake.is_online(TS - 78, NOW) is False
    assert _poll.on_air(TS - 77, TS, agentports_traffic.conf().online_seconds) is True
    assert _poll.on_air(TS - 78, TS, agentports_traffic.conf().online_seconds) is False
