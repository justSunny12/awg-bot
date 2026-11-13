"""Образцы модуля subscription: годовая подписка профиля пользователя, паузы не было."""
from __future__ import annotations

from awgbot.agent.subscription import model as m
from tests.fakeagent import MOMENT, fill
from tests.fakeagent_samples import PROFILE

END = "2027-01-01T00:00:00+00:00"
CREDIT = m.Credit(kind="year", before=0, after=0, cap=0, reason="none")
EXTENDED = m.Extended(end=END, credit=CREDIT, tell=[])
RESUMED = m.Resumed(profile=PROFILE, days=0, end=END, tell=[])

SAMPLES = {
    "code_live": False,
    "credit_for": CREDIT,
    "dates_put": m.DatesSet(start=MOMENT, end=END, status="active", tell=[]),
    "days_add": m.DaysAdded(plan=[], tell=[]),
    "days_plan": [m.DaysPlan(profile=PROFILE, old_end=MOMENT, new_end=END, from_now=False, unlimited=False)],
    "expiring": [],
    "expiry_tick": m.ExpiryReport(expired=[], tell=[]),
    "extend": EXTENDED,
    "extend_kinds": ["day", "week", "month", "year"],
    "get": fill(m.Sub, profile=PROFILE, kind="year", start=MOMENT, end=END, status="active", pause_balance=30),
    "grace_take": END,
    "pause": m.Paused(reserved_days=7, code="DUMMY", tell=[]),
    "pause_admin": 7,
    "pause_available": 30,
    "pause_tick": [],
    "remaining": 365 * 86400,
    "resume": RESUMED,
    "resume_by_code": RESUMED,
    "start": EXTENDED,
    "warned": False,
}
