"""Образцы модуля notify.eventq: одно доставленное событие администратору, ждущих нет."""
from __future__ import annotations

from awgbot.agent.notify.eventq import model as m
from tests.fakeagent import MOMENT

ENTRY = m.Entry(seq=1, at=MOMENT, name="backup_done", role="admin", pid=0, urgency="silent", state="acked", by="bot",
                mailed=False, text="DUMMY")

SAMPLES = {
    "ack": 1,
    "pending": m.Waiting(items=(), more=0),
    "recent": [ENTRY],
}
