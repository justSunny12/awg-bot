"""Почта очереди событий у шлюза без бота (`awgbot/runtime/eventmail.py`: `gateway_mailer`, `wire_nobot`).

Цена ошибки: у шлюза без бота своего интерфейса нет — событие, которое не ушло письмом, человек
увидит только командой в терминале шлюза; письмо, которое спрашивает переключатель запасного
канала (его у шлюза без бота не включают), не уйдёт никогда.
"""
from __future__ import annotations

import asyncio
import types
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.common.alertmail import WHY_GW_NOBOT
from awgbot.proto import events as ev
from awgbot.proto.eventq import Event
from awgbot.runtime import eventmail
from tests import eventkit

pytestmark = pytest.mark.unit

TZ = timezone(timedelta(hours=5))


class _Services:
    def __init__(self, *, configured: bool = True, egress: object = "198.51.100.7") -> None:
        self.configured, self.egress = configured, egress
        self.sent: list[tuple[str, dict]] = []
        self.agent = types.SimpleNamespace(events=None)

    def email_configured(self) -> bool:
        return self.configured

    def egress_probe(self):
        return self.egress

    def email_alert_fallback_enabled(self) -> bool:
        raise AssertionError("шлюз без бота переключатель запасного письма не спрашивает")

    def email_send_alert(self, text: str, **kw) -> None:
        self.sent.append((text, kw))


def _event(at: datetime | None = None) -> Event:
    return Event(seq=3, eid=3, at=(at or datetime.now(TZ)).isoformat(), kind=ev.evt_backup_refused, variant="",
                 role="admin", pid=0, urgency="normal", fields={"reason": "DUMMY"})


def test_the_letter_goes_without_the_fallback_switch_and_names_the_gateway_reason():
    s = _Services()
    assert eventmail.gateway_mailer(s, lambda: TZ)(_event()) is True
    [(text, kw)] = s.sent
    assert "DUMMY" in text and kw == {"why": WHY_GW_NOBOT}


def test_a_letter_that_waited_carries_the_moment_of_the_event():
    s = _Services()
    late = datetime.now(TZ) - timedelta(minutes=10)
    assert eventmail.gateway_mailer(s, lambda: TZ)(_event(late)) is True
    assert s.sent[0][1] == {"why": WHY_GW_NOBOT, "queued": late.isoformat()}


@pytest.mark.parametrize("kw", [{"configured": False}, {"egress": None}])
def test_without_a_mailbox_or_a_way_out_the_event_waits(kw):
    s = _Services(**kw)
    send = eventmail.gateway_mailer(s, lambda: TZ)
    assert send(_event()) is False and send(_event()) is False and s.sent == []


async def test_a_gateway_without_a_bot_mails_an_escalating_event_at_its_issue(tmp_path):
    """Выпуск будит письмо сразу: срока эскалации и минутного такта шлюз без бота не ждёт."""
    s = _Services()
    s.agent.events = eventkit.queue_at(tmp_path / "ev.db")
    eventmail.wire_nobot(s, lambda: TZ, asyncio.get_running_loop())
    await asyncio.to_thread(s.agent.events.emit, ev.evt_gateway_link_down, "loud", {})
    for _ in range(200):
        if s.sent:
            break
        await asyncio.sleep(0.01)
    assert len(s.sent) == 1 and s.sent[0][1]["why"] == WHY_GW_NOBOT
    [row] = eventkit.queued(s)
    assert row.mailed, "письмо ушло, а отметки нет — следующий такт напишет второй раз"
    await asyncio.to_thread(s.agent.events.emit, ev.evt_backup_refused, "", {"reason": "DUMMY"})
    await asyncio.sleep(0.1)
    assert len(s.sent) == 1, "событие без письма в каталоге ушло письмом"
