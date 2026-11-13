"""Старт шлюза говорит событиями очереди: замечания при запуске (с ботом и без бота) и
перезагрузка хоста (только вход с ботом — шлюз без бота о ней не говорил и не говорит);
сервер AWG о своей перезагрузке — тем же событием, своим вариантом.

Сборка входов настоящая (`run_gateway`, `run_gateway_nobot`) до поллинга или ожидания;
подменены Telegram, планировщик, канал и сокет агента. Очередь читается после остановки
отдельным подключением к той же базе шлюза.

Цена ошибки: замечание, ушедшее прежним уведомлением рядом с событием, — два сообщения о
том же; замечания шлюза без бота письмом — письма на каждый старт, которых прежде не было
(письмо у него — только критичному); перезагрузка у шлюза без бота — новое сообщение, которого
не решали говорить; перезагрузка сервера вариантом шлюза — слова о шлюзе там, где перезагрузился
сервер.
"""
from __future__ import annotations

import logging
import socket

import pytest

from awgbot.bot import notifier, texts
from awgbot.bot.events import adapter as events_adapter
from awgbot.proto import events as ev
from awgbot.render import remarks
from awgbot.runtime import hostboot, main, preflight
from awgbot.runtime.main import startup
from awgbot.util.textfmt.base import Markup
from tests import eventkit
from tests.unit.test_gateway_token_start import _Start
from tests.unit.test_gw_nobot_entry import _Run

pytestmark = pytest.mark.unit

# простое замечание с разметкой и командой в обратных кавычках, готовая разметка и простое слово
WARNS = [remarks.awg_silent("awg<DUMMY>"), Markup('<a href="https://t.me/example_bot?start=gw-1">G</a>'),
         remarks.CONF_MISSING]


def _queue(tmp_path):
    """Ждущие события базы шлюза — отдельным подключением: вход закрыл своё."""
    return eventkit.queued(eventkit.queue_at(tmp_path / "gw.db"))


async def _idle(self) -> None:
    """Интерфейс Telegram не забирает очередь: события остаются ждущими для проверки."""
    return None


@pytest.fixture()
def start(monkeypatch, tmp_path):
    s = _Start(monkeypatch, tmp_path)
    monkeypatch.setattr(events_adapter.Adapter, "run", _idle)
    return s


# ── вход с ботом ─────────────────────────────────────────────────────────────

async def test_with_a_bot_the_start_remarks_are_one_event_and_no_former_note(start, monkeypatch, tmp_path):
    monkeypatch.setattr(preflight, "collect_warnings_gateway", lambda s: list(WARNS))
    await start.run_to_polling()
    got = [e for e in _queue(tmp_path) if e.kind == ev.evt_health_startup_remarks]
    assert [(e.variant, e.role) for e in got] == [("", "admin")], got
    assert got[0].fields == {"remarks": preflight.remark_lines(WARNS)}
    assert preflight.format_warnings(WARNS) not in start.notes, "замечания ушли и прежним уведомлением"


async def test_with_a_bot_no_remarks_no_event(start, tmp_path):
    await start.run_to_polling()
    assert not [e for e in _queue(tmp_path) if e.kind == ev.evt_health_startup_remarks]


@pytest.mark.parametrize("rebooted", [True, False])
async def test_with_a_bot_a_host_reboot_is_the_gateway_variant_of_the_event(start, monkeypatch, tmp_path, rebooted):
    monkeypatch.setattr(main, "_announce_reboot", startup._announce_reboot)
    monkeypatch.setattr(hostboot, "reboot_detected", lambda db: rebooted)
    await start.run_to_polling()
    got = [e for e in _queue(tmp_path) if e.kind == ev.evt_health_host_rebooted]
    if not rebooted:
        assert got == [], "о перезагрузке сказано без перезагрузки"
        return
    assert [(e.variant, e.role, e.fields) for e in got] == [("gateway", "admin", {"host": socket.gethostname()})]
    assert texts.host_rebooted(socket.gethostname(), "агента") not in start.notes, "и прежним уведомлением"


@pytest.mark.parametrize("rebooted", [True, False])
async def test_the_server_says_a_reboot_by_the_server_variant_of_the_event(monkeypatch, tmp_path, rebooted):
    """Сервер AWG называет свою очередь: вариант server с именем хоста, прежнего уведомления нет."""
    sent: list = []

    async def notify_one(bot, chat_id, text, *a, **k):
        sent.append((chat_id, text))
    monkeypatch.setattr(notifier, "notify_one", notify_one)
    monkeypatch.setattr(hostboot, "reboot_detected", lambda db: rebooted)
    q = eventkit.queue_at(tmp_path / "ev.db")
    await startup._announce_reboot(object(), object(), "бота", events=q)
    got = eventkit.queued(q)
    assert sent == [], "перезагрузка сервера ушла и прежним уведомлением"
    if not rebooted:
        assert got == [], "о перезагрузке сказано без перезагрузки"
        return
    assert [(e.kind, e.variant, e.role, e.fields) for e in got] == [
        (ev.evt_health_host_rebooted, "server", "admin", {"host": socket.gethostname()})]


async def test_without_a_queue_a_reboot_is_a_log_line(monkeypatch, caplog):
    sent: list = []

    async def notify_one(bot, chat_id, text, *a, **k):
        sent.append((chat_id, text))
    monkeypatch.setattr(notifier, "notify_one", notify_one)
    monkeypatch.setattr(hostboot, "reboot_detected", lambda db: True)
    with caplog.at_level(logging.WARNING):
        await startup._announce_reboot(object(), object(), "бота")
    assert sent == [] and "announce_reboot" in caplog.text


# ── вход без бота ────────────────────────────────────────────────────────────

async def test_without_a_bot_the_remarks_wait_in_the_queue_and_the_reboot_is_not_said(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.gwmail")
    run = _Run(monkeypatch, tmp_path)
    monkeypatch.setattr(preflight, "collect_warnings_gateway", lambda s: list(WARNS))
    monkeypatch.setattr(hostboot, "reboot_detected", lambda db: True)
    async with run:
        pass
    got = _queue(tmp_path)
    assert [(e.kind, e.variant, e.role) for e in got] == [(ev.evt_health_startup_remarks, "", "admin")], got
    assert got[0].fields == {"remarks": preflight.remark_lines(WARNS)}
    assert not [r for r in caplog.records if r.name == "awgbot.gwmail" and "DUMMY" in r.getMessage()], \
        "замечания ушли и прежним приёмником"


def test_without_its_own_channel_the_remarks_go_by_no_letter(tmp_path):
    """У шлюза без бота письмо — только событию с письмом в каталоге; замечания при запуске
    письмом не уходили и не уходят — ждут показа в терминале."""
    q = eventkit.queue_at(tmp_path / "ev.db")
    letters: list = []
    q.own_channel_by(lambda: False)
    q.mail_by(lambda event: letters.append(event.kind) or True)
    q.emit(ev.evt_health_startup_remarks, "", {"remarks": preflight.remark_lines(WARNS)})
    assert q.escalate() == 0 and letters == []
    assert [e.kind for e in eventkit.queued(q)] == [ev.evt_health_startup_remarks]


def test_the_remark_lines_are_plain_strings_of_the_event_field():
    assert all(type(line) is str for line in preflight.remark_lines(WARNS)), "в поле события — простые строки"
