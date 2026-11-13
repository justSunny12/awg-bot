"""Старт сервера AWG говорит событиями очереди: «Замечания при запуске» (строки — те же, что у
шлюза) и «сервер перезагрузился» (вариант server), прежним уведомлением — ничего.

Сборка настоящая (`runtime/main/client.py: main`) до поллинга — та же подставная обвязка, что
у проверки порядка старта; интерфейс Telegram очередь не забирает, она читается после
остановки отдельным подключением к базе.

Цена ошибки: замечания или перезагрузка, ушедшие прежним уведомлением рядом с событием, — два
сообщения о том же; перезагрузка вариантом шлюза — слова о шлюзе там, где перезагрузился
сервер; замечания без перезагрузки или перезагрузка без неё — сообщения, которых не решали
говорить.
"""
from __future__ import annotations

import socket

import pytest

from awgbot.bot.events import adapter as events_adapter
from awgbot.proto import events as ev
from awgbot.render import remarks
from awgbot.runtime import hostboot, main, preflight
from awgbot.runtime.main import startup
from awgbot.util.textfmt.base import Markup
from tests import eventkit
from tests.unit.test_review_fixes_main_start import _Client

pytestmark = pytest.mark.unit

WARNS = [remarks.awg_silent("awg<DUMMY>"), Markup('<a href="https://t.me/example_bot?start=gw-1">G</a>'),
         remarks.CONF_MISSING]


async def _idle(self) -> None:
    """Интерфейс Telegram не забирает очередь: события остаются ждущими для проверки."""
    return None


@pytest.fixture()
def start(monkeypatch, tmp_path, fake_awg, fake_routing):
    c = _Client(monkeypatch, tmp_path)
    monkeypatch.setattr(events_adapter.Adapter, "run", _idle)
    c.notes = []

    async def notify_one(bot, chat_id, text, *a, **k):
        c.notes.append(text)
    monkeypatch.setattr(main, "notify_one", notify_one)
    return c


def _rebooted(monkeypatch, start, rebooted: bool) -> None:
    """Перезагрузка — настоящим шагом старта; конец стартовых задач — после него, как у обвязки."""
    monkeypatch.setattr(hostboot, "reboot_detected", lambda db: rebooted)

    async def reboot(*a, **k):
        await startup._announce_reboot(*a, **k)
        start.events.append("after_start_done")
    monkeypatch.setattr(main, "_announce_reboot", reboot)


def _queue(tmp_path) -> list:
    return eventkit.queued(eventkit.queue_at(tmp_path / "bot.db"))


@pytest.mark.parametrize("rebooted", [True, False])
async def test_the_server_start_says_its_remarks_and_its_reboot_by_events(start, monkeypatch, tmp_path, rebooted):
    monkeypatch.setattr(preflight, "collect_warnings", lambda s, ok: list(WARNS))
    _rebooted(monkeypatch, start, rebooted)
    await start.run()
    got = [e for e in _queue(tmp_path) if e.kind in (ev.evt_health_startup_remarks, ev.evt_health_host_rebooted)]
    want = [(ev.evt_health_startup_remarks, "", "admin", {"remarks": preflight.remark_lines(WARNS)})]
    if rebooted:
        want.append((ev.evt_health_host_rebooted, "server", "admin", {"host": socket.gethostname()}))
    assert [(e.kind, e.variant, e.role, e.fields) for e in got] == want
    assert start.notes == [], "старт сказал что-то и прежним уведомлением"


async def test_no_remarks_no_event(start, monkeypatch, tmp_path):
    _rebooted(monkeypatch, start, False)
    await start.run()
    assert not [e for e in _queue(tmp_path) if e.kind == ev.evt_health_startup_remarks]
