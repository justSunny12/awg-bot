"""Приостановка владельца и администратора, её снятие (вручную, тактом, кодом из письма) и слова о ней.

Цена ошибки: приостановка не закрывает доступ (бесплатные дни) или не возвращает неиспользованные дни на
счёт; владелец снимает приостановку, которую поставил администратор; открытая приостановка снимается
тактом сама; держатель узнаёт «доступ вернулся», когда его устройство закрыто другой причиной; код из
письма снимает приостановку дважды или чужую; истёкшую подписку можно приостановить.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ._make import expire, mail_of, subscribed

PAUSED, RESUMED = "evt_subscription_paused", "evt_subscription_resumed"


def _why(e):
    return e.value.name, e.value.data.get("why")


def _at(s) -> datetime:
    return datetime.fromisoformat(s)


def _year(w, tg=700, name="Ann"):
    return subscribed(w, tg, "year", name)


# ── приостановка владельца ───────────────────────────────────────────────────

def test_pause_takes_days_from_the_account_shifts_the_end_and_closes_access(w):
    p = _year(w)
    d = w.dev(p)
    end = _at(w.subscription.get(p).end)
    with w.as_(700):
        got = w.subscription.pause(p, 5)
    assert got.reserved_days == 5 and _at(got.until) == w.clock.now() + timedelta(days=5)
    assert w.subscription.code_live() is False, "приостановка сама завела код выхода письмом"
    s = w.subscription.get(p)
    assert _at(s.end) == end + timedelta(days=5), "конец не сдвинут на взятые дни"
    assert (s.pause.mode, s.pause.reserved_days, s.pause_balance) == ("user", 5, 23)
    assert (s.can_pause, s.can_resume) == (False, True)
    assert w.profile_reasons(p) == ["paused"] and w.reasons(d) == ["paused"], "приостановка не закрыла доступ"


def test_pause_without_days_takes_the_whole_account_and_more_than_it_takes_what_there_is(w):
    p = _year(w)
    with w.as_(700):
        assert w.subscription.pause(p).reserved_days == 28
    q = _year(w, 701, "B")
    with w.as_(701):
        assert w.subscription.pause(q, 40).reserved_days == 28


def test_the_code_is_shown_only_in_the_answer(w):
    p = _year(w)
    with w.as_(700):
        w.subscription.pause(p, 3)
        code = w.subscription.resume_code(p)
    assert code not in repr(w.subscription.get(p)), "код выхода виден в чтении подписки"
    assert all(code not in repr(e.fields) for e in w.events("subscription").of(PAUSED))


@pytest.mark.parametrize("state", ["no_term", "expired", "paused", "empty_account"])
def test_pause_is_refused_when_it_cannot_be_and_writes_nothing(w, state):
    p = subscribed(w, 700, None if state == "no_term" else ("day" if state == "empty_account" else "year"))
    if state == "expired":
        expire(w, p)
    if state == "paused":
        with w.as_(700):
            w.subscription.pause(p, 2)
    before = w.subscription.get(p)
    assert before.can_pause is False
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.pause(p, 1)
    assert _why(e) == ("failed", "no_pause")
    assert w.subscription.get(p) == before, "отказанная приостановка что-то записала"


def test_pause_is_refused_from_the_end_itself_not_from_the_expiry_tick(w):
    """Срок вышел, а такт сроков ещё не прошёл: в базе подписка числится действующей, дни на счёте есть."""
    p = _year(w)
    end = _at(w.subscription.get(p).end)
    w.clock.set(end - timedelta(seconds=1))
    assert w.subscription.get(p).can_pause is True, "до конца срока приостановка доступна"
    w.clock.set(end)
    before = w.subscription.get(p)
    assert (before.can_pause, before.pause_balance > 0) == (False, True)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.pause(p, 1)
    assert _why(e) == ("failed", "no_pause")
    assert w.subscription.get(p) == before, "отказанная приостановка что-то записала"


def test_the_holder_is_told_about_the_pause(w):
    p = _year(w)
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(700):
        w.subscription.pause(p, 3)
    holder_part = w.users.get(w.devices.get(d).holder).participant
    assert [e.to for e in w.events("subscription").of(PAUSED)] == [(To("holder", holder_part),)]


# ── снятие ───────────────────────────────────────────────────────────────────

def test_resume_returns_the_unused_days_and_moves_the_end_back(w):
    p = _year(w)
    d = w.dev(p)
    end = _at(w.subscription.get(p).end)
    with w.as_(700):
        w.subscription.pause(p, 7)
    w.clock.shift(hours=30)                                # два дня по факту (счёт — вверх)
    with w.as_(700):
        got = w.subscription.resume(p)
    s = w.subscription.get(p)
    assert got.days == 2 and _at(s.end) == end + timedelta(days=2), "конец не по фактическим дням"
    assert s.pause is None and s.pause_balance == 26, "неиспользованные дни не вернулись на счёт"
    assert w.profile_reasons(p) == [] and w.reasons(d) == []


def test_resume_without_a_pause_refuses(w):
    p = _year(w)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.resume(p)
    assert _why(e) == ("failed", "not_paused")


def test_the_owner_does_not_lift_an_admin_pause(w):
    p = _year(w)
    w.subscription.pause_admin(p, 5)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.resume(p)
    assert _why(e) == ("denied", "admin_pause")
    assert w.subscription.get(p).pause.mode == "admin_fixed"


def test_the_admin_lifts_any_pause_and_tells_the_owner_if_asked(w):
    p = _year(w)
    w.subscription.pause_admin(p, 0)
    with w.as_(1):
        w.subscription.resume(p)
    got = w.events("subscription").of(RESUMED)
    assert [(e.variant, e.to) for e in got] == [("by_admin", (To("user", w.participant_of(p)),))]
    q = _year(w, 701, "B")
    w.subscription.pause_admin(q, 0)
    w.events("subscription").clear()
    with w.as_(1):
        w.subscription.resume(q, notify=False)
    assert w.events("subscription").of(RESUMED) == []


def test_the_holder_hears_of_the_resume_only_if_the_device_is_open_entirely(w):
    p = _year(w)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    w.hand(a, 700, 800)
    w.hand(b, 700, 801)
    with w.as_(1):
        w.blocks.device_block(b, "admin_notified")
    with w.as_(700):
        w.subscription.pause(p, 3)
        w.subscription.resume(p)
    told = {t.participant for e in w.events("subscription").of(RESUMED) for t in e.to}
    held_a = w.users.get(w.devices.get(a).holder).participant
    held_b = w.users.get(w.devices.get(b).holder).participant
    assert held_a in told and held_b not in told, "держателю закрытого устройства сказано «доступ вернулся»"
    assert {e.variant for e in w.events("subscription").of(RESUMED)} == {"by_owner"}


def test_resume_keeps_the_other_reasons_of_the_profile(w):
    p = _year(w)
    d = w.dev(p)
    w.blocks.profile_block(p, "admin_silent")
    with w.as_(700):
        w.subscription.pause(p, 3)
        w.subscription.resume(p)
    assert w.profile_reasons(p) == ["admin_silent"] and w.reasons(d) == ["admin_silent"]


# ── приостановка администратора ──────────────────────────────────────────────

def test_a_fixed_admin_pause_shifts_the_end_and_closes_access_silently(w):
    p = _year(w)
    d = w.dev(p)
    end = _at(w.subscription.get(p).end)
    assert w.subscription.pause_admin(p, 4) == 4
    s = w.subscription.get(p)
    assert (s.pause.mode, _at(s.end)) == ("admin_fixed", end + timedelta(days=4))
    assert s.pause_balance == 28, "приостановка администратора тронула счёт владельца"
    assert w.reasons(d) == ["paused"]
    assert w.events("subscription").of(PAUSED) == [], "приостановка администратора что-то сказала"


def test_an_open_admin_pause_has_no_end_and_keeps_the_real_one(w):
    p = _year(w)
    end = w.subscription.get(p).end
    assert w.subscription.pause_admin(p, 0) == 0
    s = w.subscription.get(p)
    assert (s.pause.mode, s.pause.until, s.end, s.end_shown) == ("admin_open", None, None, end)
    assert s.left_s == int((_at(end) - w.clock.now()).total_seconds()), "остаток открытой приостановки — не до end_shown"


def test_an_admin_pause_on_a_paused_or_unlimited_profile_does_nothing(w):
    p = _year(w)
    w.subscription.pause_admin(p, 3)
    assert w.subscription.pause_admin(p, 5) == 0
    u = subscribed(w, 701, None, "U")
    assert w.subscription.pause_admin(u, 5) == 0
    assert w.profile_reasons(u) == [], "подписке без срока поставлена приостановка"


def test_resume_admin_closes_only_the_admin_pause(w):
    p = _year(w)
    assert w.subscription.resume_admin(p) is None
    with w.as_(700):
        w.subscription.pause(p, 3)
    assert w.subscription.resume_admin(p) is None, "снята приостановка владельца"
    assert w.subscription.get(p).pause.mode == "user"
    q = _year(w, 701, "B")
    w.subscription.pause_admin(q, 0)
    got = w.subscription.resume_admin(q)
    assert got is not None and got.profile == q and w.subscription.get(q).pause is None


def test_resume_admin_tells_the_owner_nothing(w):
    p = _year(w)
    w.subscription.pause_admin(p, 3)
    w.subscription.resume_admin(p)
    assert not [e for e in w.events("subscription").of(RESUMED) if any(t.role == "user" for t in e.to)]


def test_the_frozen_remainder_does_not_shrink_on_a_pause(w):
    p = _year(w)
    w.subscription.pause_admin(p, 0)
    frozen = w.subscription.get(p).pause.frozen_s
    w.clock.shift(days=20)
    assert w.subscription.get(p).pause.frozen_s == frozen > 0, "замороженный остаток убывает на приостановке"


# ── такт приостановок ────────────────────────────────────────────────────────

def test_the_pause_tick_lifts_due_fixed_ones_and_leaves_the_open_and_the_young(w):
    due, young, opened = _year(w, 700, "Due"), _year(w, 701, "Young"), _year(w, 702, "Open")
    w.subscription.pause_admin(due, 2)
    w.clock.shift(days=1)
    w.subscription.pause_admin(young, 5)
    w.subscription.pause_admin(opened, 0)
    w.clock.shift(days=1, minutes=1)
    w.tick("subscription.expiry")
    assert w.subscription.get(due).pause is None
    assert w.subscription.get(young).pause is not None and w.subscription.get(opened).pause is not None
    assert {e.variant for e in w.events("subscription").of(RESUMED)} <= {"auto"}


def test_a_due_owner_pause_ends_by_itself(w):
    p = _year(w)
    with w.as_(700):
        w.subscription.pause(p, 1)
    w.clock.shift(days=1, minutes=1)
    w.tick("subscription.expiry")
    assert w.subscription.get(p).pause is None
    assert [e.variant for e in w.events("subscription").of(RESUMED)] == ["auto"]


# ── код из письма ────────────────────────────────────────────────────────────

def test_the_code_lifts_the_owner_pause_once(w):
    p = _year(w)
    with w.as_(700):
        w.subscription.pause(p, 5)
        code = w.subscription.resume_code(p)
    assert w.subscription.code_live() is True
    got = w.subscription.resume_by_code(code)
    assert got is not None and got.profile == p
    assert w.subscription.resume_by_code(code) is None, "код выхода сработал второй раз"
    assert w.subscription.code_live() is False
    assert [e.variant for e in w.events("subscription").of(RESUMED)] == ["email_code"]
    assert To("user", w.participant_of(p)) in w.events("subscription").of(RESUMED)[0].to


def test_a_wrong_code_lifts_nothing(w):
    p = _year(w)
    with w.as_(700):
        w.subscription.pause(p, 5)
    assert w.subscription.resume_by_code("DUMMY-wrong") is None
    assert w.subscription.get(p).pause is not None


def test_the_mail_tick_lifts_by_the_letter_subject_and_replies(w):
    mail = mail_of(w)
    mail.enabled = True
    p = _year(w)
    with w.as_(700):
        w.subscription.pause(p, 5)
        code = w.subscription.resume_code(p)
    mail.letter(code)
    w.tick("subscription.mail_codes")
    assert w.subscription.get(p).pause is None
    assert mail.api.calls_of("reply"), "принятому письму не ответили"


def test_a_reply_that_breaks_does_not_lose_the_other_letters(w):
    """Взятые письма уже помечены прочитанными: сбой ответа на первое не обрывает разбор второго."""
    mail = mail_of(w)
    mail.enabled = True
    a, b = _year(w), _year(w, 701, "B")
    codes = []
    for tg, p in ((700, a), (701, b)):
        with w.as_(tg):
            w.subscription.pause(p, 5)
            codes.append(w.subscription.resume_code(p))
    for code in codes:
        mail.letter(code)
    replies: list[object] = []

    def reply(letter, kind, subject, body):
        replies.append(letter)
        if len(replies) == 1:
            raise OSError("DUMMY: mark not written")
        return True
    mail.api.reset("reply").answer_with("reply", reply)
    w.tick("subscription.mail_codes")
    assert w.subscription.get(a).pause is None and w.subscription.get(b).pause is None
    assert len(replies) == 2, "второму письму не ответили после сбоя ответа первому"


def test_the_mail_tick_reads_nothing_when_the_exit_by_mail_is_off_or_no_code_lives(w):
    mail = mail_of(w)
    p = _year(w)
    w.tick("subscription.mail_codes")                     # кода нет
    with w.as_(700):
        w.subscription.pause(p, 5)
        w.subscription.resume_code(p)
    w.tick("subscription.mail_codes")                     # выход письмом выключен
    assert mail.api.calls_of("unread_take") == [], "ящик читается без нужды"


def test_an_unread_mailbox_is_not_a_failure_and_the_pause_stays(w):
    mail = mail_of(w)
    mail.enabled = True
    p = _year(w)
    with w.as_(700):
        w.subscription.pause(p, 5)
        w.subscription.resume_code(p)
    mail.api.reset("unread_take").refuse("unread_take", "failed", {"why": "read", "check": "", "detail": "DUMMY"})
    w.tick("subscription.mail_codes")                     # отказ ящика такт не срывает
    assert w.subscription.get(p).pause is not None


# ── такты ────────────────────────────────────────────────────────────────────

def test_the_mail_job_is_a_network_tick_with_jitter_woken_by_the_mailbox(make):
    w = make(settings={"email.poll_interval_sec": 120})
    job = w.job("subscription.mail_codes")
    when = job.when() if callable(job.when) else job.when
    from awgbot.agent.kernel.sched import Every
    assert when == Every(120)
    assert job.network is True and 0 < job.jitter <= 120, "сетевой такт почты без сдвига или со сдвигом больше периода"
    assert job.wake == ("notify.mail",) and job.acts == "decision"
    assert {d.key for d in job.rethink} == {"email.poll_interval_sec"}
