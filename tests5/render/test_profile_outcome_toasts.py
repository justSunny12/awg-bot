"""Всплывашки итога продления, снятия паузы и удаления профиля администратором: следа-итога больше нет, поэтому то,
чего человек больше нигде не увидит (начисленные дни паузы, списанные дни, число снятых устройств), — в них целиком;
имя — простым текстом.

Цена ошибки: начисленные продлением дни паузы и списанные снятием дни пропали бы из чата бесследно; имя с «&amp;» во
всплывашке — разметка, которую Telegram в ней не разбирает.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.profiles import delete, extend, resume

TZ = timezone(timedelta(hours=3))
CLOCK = Clock(TZ, datetime(2026, 9, 15, 12, 0, tzinfo=TZ))
END = Moment("2026-11-12T18:00:00+03:00")


@pytest.mark.parametrize("kind, credit, reason, tail", [
    ("month", "month", "credited", " · дней паузы +2 → 6"),
    ("year", "year", "cap", " · дни паузы не начислены, доступно 6"),
    ("week", "week", "credited", ""),
])
def test_the_extend_toast_carries_the_credited_pause_days(kind, credit, reason, tail):
    said = extend.extended_toast(CLOCK, "A&B", kind, END, credit_kind=credit, reason=reason, before=4, after=6)
    assert said.startswith("A&B: подписка продлена на ") and said.endswith(f"до {CLOCK.end(END)}{tail}")


def test_the_extend_toast_of_a_forever_term():
    said = extend.extended_toast(CLOCK, "A", "forever", None, credit_kind="", reason="", before=0, after=0)
    assert said == "A: подписка теперь бессрочная"


@pytest.mark.parametrize("days, end, want", [
    (3, END, f"▶️ A&B: пауза снята · списано 3 дн. · подписка до {CLOCK.end(END)}"),
    (0, None, "▶️ A&B: пауза снята · подписка бессрочная"),
])
def test_the_resume_toast_carries_the_spent_days_and_the_end(days, end, want):
    assert resume.resumed_toast(CLOCK, "A&B", days, end) == want


def test_the_delete_toast_names_the_profile_as_plain_text():
    assert delete.deleted_toast("A&B", 0) == "Профиль A&B удалён"
    assert delete.deleted_toast("A&B", 2) == "Профиль A&B удалён вместе с 2 устройствами"
