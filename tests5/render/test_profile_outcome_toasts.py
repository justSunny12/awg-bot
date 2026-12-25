"""Всплывашки итога правки профиля администратором: продление, снятие паузы, удаление, не удалено, период, лимиты,
блокировка. Итог — на месте, следа ниже нет: то, чего человек больше нигде не увидит (начисленные и списанные дни
паузы, число снятых устройств, что осталось неснятым), — в них целиком; имя — простым текстом; конец срока — без метки
пояса.

Цена ошибки: начисленные продлением дни паузы и списанные снятием дни пропали бы из чата бесследно; имя с «&amp;» во
всплывашке — разметка, которую Telegram в ней не разбирает; неудалённый профиль не говорит, по каким устройствам доступ
остался бы; полночь периода читается как «00:00», а бессрочный — как период без конца.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.proto.types import Moment
from awgbot.render import blocks
from awgbot.render.clock import INFINITY, Clock
from awgbot.render.profiles import delete, edit, extend, kinds, period, resume
from awgbot.render.units import volume

TZ = timezone(timedelta(hours=3))
CLOCK = Clock(TZ, datetime(2026, 9, 15, 12, 0, tzinfo=TZ))
END = Moment("2026-09-20T18:00:00+03:00")          # в месяце «сейчас»: `end` — со временем и меткой пояса
GB = 1024 ** 3


def _toast(kind: str, credit: str, reason: str, *, name: str = "A&B", end: Moment | None = END) -> str:
    return extend.extended_toast(CLOCK, name, kind, end, credit_kind=credit, reason=reason, before=4, after=6)


def test_the_extend_toast_names_the_profile_as_is_the_kind_and_the_end_without_a_label():
    said = _toast("week", "week", "credited")
    assert said.startswith("A&B") and kinds.accusative("week") in said
    assert said.endswith(CLOCK.end_bare(END)) and CLOCK.label() not in said, said


def test_the_extend_toast_carries_the_credited_pause_days():
    base = _toast("month", "week", "credited")         # счёта паузы у вида нет — хвоста нет
    credited = _toast("month", "month", "credited")
    assert credited.startswith(base) and credited != base
    tail = credited[len(base):]
    assert "+2" in tail and "6" in tail, tail


@pytest.mark.parametrize("reason", ["expired", "grace", "cap"])
def test_the_extend_toast_says_the_days_were_not_credited(reason):
    base, said = _toast("year", "week", "credited"), _toast("year", "year", reason)
    tail = said[len(base):]
    assert said.startswith(base) and "6" in tail and "+" not in tail, tail
    assert said != _toast("year", "year", "credited")


def test_the_extend_toast_of_a_forever_term():
    said = _toast("forever", "", "", end=None)
    assert said.startswith("A&B") and said != _toast("month", "", "")
    assert not re.search(r"\d", said), "у бессрочной нет ни даты, ни счёта"


def test_the_resume_toast_carries_the_spent_days_and_the_end_without_a_label():
    spent, none = resume.resumed_toast(CLOCK, 3, END), resume.resumed_toast(CLOCK, 0, END)
    sp, nn = spent.split(" · "), none.split(" · ")
    assert len(sp) == len(nn) + 1 and [sp[0], *sp[2:]] == nn and "3" in sp[1], (spent, none)
    assert spent.endswith(CLOCK.end_bare(END)) and CLOCK.label() not in spent
    assert resume.resumed_toast(CLOCK, 0, None) != none
    assert not re.search(r"\d", resume.resumed_toast(CLOCK, 0, None))


def test_the_delete_toast_names_the_profile_as_plain_text():
    alone, with_two = delete.deleted_toast("A&B", 0), delete.deleted_toast("A&B", 2)
    assert "A&B" in alone and "&amp;" not in alone
    assert with_two.startswith(alone) and "2" in with_two[len(alone):]
    assert delete.deleted_toast("A&B", 1) != with_two.replace("2", "1")


def test_kept_names_one_device_counts_several_and_says_part_without_names():
    one, two, none = delete.kept("A&B", ["<x>"]), delete.kept("A&B", ["qq", "zz"]), delete.kept("A&B", [])
    assert len({one, two, none}) == 3
    assert "<x>" in one and "&lt;" not in one and "A&B" in one, "всплывашка — простой текст, имена как есть"
    assert "2" in two and "qq" not in two and "zz" not in two, "несколько — счётом, без имён"
    assert not re.search(r"\d", none), none
    for said in (one, two, none):
        assert "  " not in said and "«»" not in said, said


def test_kept_counts_many_devices_in_the_right_form():
    assert delete.kept("N", ["a"] * 5) != delete.kept("N", ["a"] * 2).replace("2", "5")


def test_the_period_toast_drops_the_midnight_time_and_says_forever():
    midnight, noon = Moment("2026-09-01T00:00:00+03:00"), Moment("2026-09-01T12:30:00+03:00")
    assert CLOCK.date(midnight) in period.changed_toast(CLOCK, midnight, None)
    assert CLOCK.dt_bare(midnight) not in period.changed_toast(CLOCK, midnight, None), "полночь — без «00:00»"
    assert CLOCK.dt_bare(noon) in period.changed_toast(CLOCK, noon, None)
    bounded = period.changed_toast(CLOCK, midnight, Moment("2026-10-01T00:00:00+03:00"))
    endless = period.changed_toast(CLOCK, midnight, None)
    assert bounded != endless and CLOCK.date(Moment("2026-10-01T00:00:00+03:00")) in bounded
    assert CLOCK.date(Moment("2026-10-01T00:00:00+03:00")) not in endless
    assert CLOCK.label() not in bounded + endless + period.changed_toast(CLOCK, noon, END)


def test_the_limit_toasts_say_before_and_after_and_infinity_for_none():
    up, down = edit.devices_toast(0, 3), edit.devices_toast(3, 0)
    assert up != down and INFINITY in up and "3" in up
    assert up.index(INFINITY) < up.index("3") and down.index("3") < down.index(INFINITY), "было → стало, по порядку"
    traffic = edit.traffic_toast(0, 50 * GB)
    assert INFINITY in traffic and volume(50 * GB) in traffic and traffic.index(INFINITY) < traffic.index(volume(50 * GB))


def test_the_block_toasts_name_the_profile_as_is():
    for said in (blocks.profile_blocked("A&B", silent=True), blocks.profile_blocked("A&B", silent=False),
                 blocks.profile_unblocked("A&B")):
        assert "A&B" in said and "&amp;" not in said
    assert blocks.profile_blocked("A&B", silent=True) != blocks.profile_blocked("A&B", silent=False)


def test_lifting_one_of_two_manual_blocks_says_which_one():
    assert blocks.one_lifted(blocks.SILENT) != blocks.one_lifted(blocks.NOTIFIED)
