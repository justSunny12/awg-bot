"""Срок: начало, продление и его правило, правка дат, дни объявления, начисление счёта приостановки.

Цена ошибки: продление бессрочной или «навсегда» портит строку срока; вид короче долга отсрочки даёт
отрицательный период; продление истёкшей не открывает доступ или открывает снятое вручную; счётчики
периода не обнуляются — предел периода считает прошлый период; месяц считается в поясе хранения — конец
сдвигается на день у пользователей восточнее; одно объявление с днями начисляет их дважды; владельцу
приходит слово о правке, которую администратор велел не сообщать.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ..traffic._make import ZONE, calendar, moment
from ._make import expire, subscribed

EXTENDED, CHANGED, EXPIRED = "evt_subscription_extended", "evt_subscription_period_changed", "evt_subscription_expired"


def _why(e):
    return e.value.name, e.value.data.get("why")


def _at(s: str) -> datetime:
    return datetime.fromisoformat(s)


def test_get_of_a_missing_profile_refuses(w):
    with pytest.raises(ApiError) as e:
        w.subscription.get(999)
    assert _why(e) == ("failed", "no_profile")


def test_a_profile_without_a_term_reads_as_active_without_an_end(w):
    """Строка срока ленивая: профиль без неё — без срока, активен, приостанавливать нечего."""
    p = subscribed(w, 700, None)
    s = w.subscription.get(p)
    assert (s.kind, s.start, s.end, s.end_shown, s.status, s.left_s) == (None, None, None, None, "active", 0)
    assert (s.pause, s.can_pause, s.can_resume) == (None, False, False)


def test_start_opens_the_first_period_from_now_in_the_display_zone(w):
    p = subscribed(w, 700, "month")
    s = w.subscription.get(p)
    assert (s.kind, s.status) == ("month", "active")
    assert _at(s.start) == w.clock.now()
    end = _at(s.end).astimezone(ZoneInfo(ZONE))
    now = w.clock.now().astimezone(ZoneInfo(ZONE))
    assert (end.month, end.day, end.hour) == (now.month + 1, now.day, now.hour), "месяц посчитан не календарно"
    assert s.left_s == int((_at(s.end) - w.clock.now()).total_seconds())


def test_start_credits_the_pause_account_by_the_first_payment(w):
    assert w.subscription.get(subscribed(w, 700, "year")).pause_balance == 28
    assert w.subscription.get(subscribed(w, 701, "month", "B")).pause_balance == 2
    assert w.subscription.get(subscribed(w, 702, "day", "C")).pause_balance == 0


def test_start_of_a_kind_missing_from_the_settings_refuses(make):
    w = make(settings={"subscription.period_choices": ["month", "year"]})
    p = w.user(700)
    with pytest.raises(ApiError) as e:
        w.subscription.start(p, "week")
    assert _why(e) == ("failed", "kind") and e.value.data.get("kind") == "week"


def test_the_month_ends_at_the_end_of_a_short_month(make):
    """31 января по поясу показа + месяц — 28 февраля, а не 3 марта."""
    w = make(start=datetime(2026, 1, 31, 10, 0, tzinfo=ZoneInfo(ZONE)))
    p = subscribed(w, 700, "month")
    end = _at(w.subscription.get(p).end).astimezone(ZoneInfo(ZONE))
    assert (end.month, end.day) == (2, 28)


# ── продление: отказы ────────────────────────────────────────────────────────

def test_an_unlimited_subscription_is_not_extended_and_nothing_is_touched(w):
    p = subscribed(w, 700, None)
    with w.as_(1), pytest.raises(ApiError) as e:
        w.subscription.extend(p, "month", False)
    assert _why(e) == ("failed", "unlimited")
    assert w.subscription.get(p).kind is None


def test_never_is_refused_to_everyone(w):
    p = subscribed(w, 700, "month")
    before = w.subscription.get(p)
    with w.as_(1), pytest.raises(ApiError) as e:
        w.subscription.extend(p, "never", False)
    assert _why(e) == ("failed", "forever")
    assert w.subscription.get(p).end == before.end


def test_an_unknown_kind_is_named_before_the_profile(make):
    w = make(settings={"subscription.period_choices": ["month", "year"]})
    with w.as_(1), pytest.raises(ApiError) as e:
        w.subscription.extend(999, "week", False)
    assert _why(e) == ("failed", "kind")


def test_extend_of_a_missing_profile_refuses(w):
    with w.as_(1), pytest.raises(ApiError) as e:
        w.subscription.extend(999, "month", False)
    assert _why(e) == ("failed", "no_profile")


# ── продление ────────────────────────────────────────────────────────────────

def test_extend_without_the_remainder_starts_from_now(w):
    p = subscribed(w, 700, "month")
    w.clock.shift(days=10)
    with w.as_(1):
        got = w.subscription.extend(p, "week", False)
    s = w.subscription.get(p)
    assert (s.kind, _at(s.start)) == ("week", w.clock.now())
    assert _at(s.end) - w.clock.now() == timedelta(days=7)
    assert got.end == s.end_shown


def test_extend_with_the_remainder_adds_it(w):
    p = subscribed(w, 700, "week")
    w.clock.shift(days=2)
    with w.as_(1):
        w.subscription.extend(p, "week", True)
    s = w.subscription.get(p)
    assert _at(s.end) - w.clock.now() == timedelta(days=12), "остаток прежнего периода не прибавлен"


def test_extend_of_an_expired_profile_takes_off_only_expiry(w):
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    with w.as_(1):
        w.blocks.device_block(d, "admin_silent")
    expire(w, p)
    assert set(w.reasons(d)) == {"expiry", "admin_silent"}
    with w.as_(1):
        w.subscription.extend(p, "month", False)
    assert w.subscription.get(p).status == "active"
    assert w.reasons(d) == ["admin_silent"], "продление сняло не только истечение"
    assert w.profile_reasons(p) == []


def test_extend_zeroes_the_period_counters_and_keeps_the_month(w):
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    w.use(d, 900)
    with w.as_(1):
        w.subscription.extend(p, "month", False)
    u = w.traffic.of_device(d)
    assert (u.period.rx, u.month.rx) == (0, 900), "новый период не обнулил счётчики периода"


def test_extend_tells_the_owner_unless_told_not_to(w):
    p = subscribed(w, 700, "month")
    with w.as_(1):
        w.subscription.extend(p, "month", False)
        w.subscription.extend(p, "month", False, notify=False)
    got = w.events("subscription").of(EXTENDED)
    assert [(e.variant, e.to) for e in got] == [("dated", (To("user", w.participant_of(p)),))]


def test_extend_of_the_admin_profile_tells_nobody(w):
    a = w.users.admin().id
    w.subscription.start(a, "month")
    with w.as_(1):
        w.subscription.extend(a, "month", False)
    assert w.events("subscription").of(EXTENDED) == []


def test_extend_tells_a_holder_whose_access_came_back(w):
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    w.hand(d, 700, 800)
    expire(w, p)
    w.events("subscription").clear()
    with w.as_(1):
        w.subscription.extend(p, "month", False, notify=False)
    roles = [{t.role for t in e.to} for e in w.events("subscription").of(EXTENDED)]
    assert roles == [{"holder"}], "держателю не сказано о вернувшемся доступе"


def test_extend_does_not_tell_a_holder_whose_device_stays_closed(w):
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
    expire(w, p)
    w.events("subscription").clear()
    with w.as_(1):
        w.subscription.extend(p, "month", False, notify=False)
    assert w.events("subscription").of(EXTENDED) == [], "держателю сказано «доступ вернулся», хотя устройство закрыто"


def test_extend_credits_the_pause_account(w):
    p = subscribed(w, 700, "month")
    with w.as_(1):
        got = w.subscription.extend(p, "month", False)
    assert (got.credit.kind, got.credit.before, got.credit.after, got.credit.reason) == ("month", 2, 4, "credited")
    assert w.subscription.get(p).pause_balance == 4


def test_an_expired_month_gets_no_credit_on_renewal(w):
    p = subscribed(w, 700, "month")
    expire(w, p)
    with w.as_(1):
        got = w.subscription.extend(p, "month", False)
    assert (got.credit.reason, got.credit.after) == ("expired", 2)


def test_credit_for_tells_ahead(w):
    p = subscribed(w, 700, "month")
    assert w.subscription.credit_for(p, "month").after == 4
    assert w.subscription.credit_for(None, "year").after == 28, "счёт будущего профиля — по первой оплате"
    assert w.subscription.credit_for(None, "day").after == 0


# ── долг отсрочки и перечень видов ───────────────────────────────────────────

def _graced_year(w, tg=700):
    p = subscribed(w, tg, "year")
    w.clock.shift(days=364)                                # до конца — сутки: отсрочку предлагают
    assert w.subscription.get(p).grace.offer_days > 0, "отсрочку не предлагают у конца годовой — тест не про то"
    with w.as_(tg):
        w.subscription.grace_take(p)
    return p


def test_a_kind_not_longer_than_the_grace_debt_is_refused_with_the_debt(w):
    p = _graced_year(w)
    debt = w.subscription.get(p).grace.debt_s
    assert debt >= 7 * 86400, "долг отсрочки 14 дней не дотягивает до недели — тест не про то"
    end = w.subscription.get(p).end
    with w.as_(1), pytest.raises(ApiError) as e:
        w.subscription.extend(p, "week", False)
    assert _why(e) == ("failed", "debt") and e.value.data.get("days") == debt // 86400
    assert w.subscription.get(p).end == end, "отказ продления что-то записал"


def test_the_debt_is_taken_off_the_next_period(w):
    p = _graced_year(w)
    debt = w.subscription.get(p).grace.debt_s
    with w.as_(1):
        got = w.subscription.extend(p, "month", False)
    s = w.subscription.get(p)
    want = calendar(ZONE)(w.clock.now(), "month", 0) - timedelta(seconds=debt)
    assert _at(s.end) == want, "долг отсрочки не вычтен из нового периода"
    assert s.grace.debt_s == 0 and got.credit.reason == "grace"


def test_extend_kinds_keep_the_order_of_the_settings_without_never_and_short_kinds(w):
    p = subscribed(w, 700, "month")
    assert w.subscription.extend_kinds(p) == ["day", "week", "month", "year"]
    g = _graced_year(w, 701)
    assert w.subscription.extend_kinds(g) == ["month", "year"], "вид не длиннее долга остался в перечне"


def test_extend_kinds_of_an_unlimited_subscription_are_none(w):
    assert w.subscription.extend_kinds(subscribed(w, 700, None)) == []


def test_extend_kinds_of_a_missing_profile_refuse(w):
    with pytest.raises(ApiError) as e:
        w.subscription.extend_kinds(999)
    assert _why(e) == ("failed", "no_profile")


def test_kinds_carry_the_labels_from_the_settings(make):
    w = make(settings={"subscription.period_choices": ["month", "year"],
                       "subscription.period_labels": {"month": "Месяц"}})
    assert [(k.kind, k.label) for k in w.subscription.kinds()] == [("month", "Месяц"), ("year", "")]


def test_rules_are_the_values_of_the_settings(make):
    w = make(settings={"pause.monthly_pause_days": 3, "pause.pause_max_total_days": 30, "grace.grace_days": 7})
    r = w.subscription.rules()
    assert (r.pause_month_days, r.pause_total_days, r.grace_days) == (3, 30, 7)


# ── правка дат ───────────────────────────────────────────────────────────────

def test_dates_into_the_past_expire_with_the_blocks(w):
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    now = w.clock.now()
    with w.as_(1):
        got = w.subscription.dates_put(p, moment(now - timedelta(days=30)), moment(now - timedelta(hours=1)))
    assert got.status == "expired"
    assert w.profile_reasons(p) == ["expiry"] and w.reasons(d) == ["expiry"]


def test_dates_into_the_future_bring_an_expired_profile_back(w):
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    expire(w, p)
    now = w.clock.now()
    with w.as_(1):
        got = w.subscription.dates_put(p, moment(now), moment(now + timedelta(days=5)))
    assert got.status == "active" and w.reasons(d) == []


def test_dates_without_a_status_change_tell_the_period_changed(w):
    p = subscribed(w, 700, "month")
    now = w.clock.now()
    with w.as_(1):
        w.subscription.dates_put(p, moment(now), moment(now + timedelta(days=50)))
        w.subscription.dates_put(p, moment(now), moment(now + timedelta(days=60)), notify=False)
    got = w.events("subscription").of(CHANGED)
    assert [e.to for e in got] == [(To("user", w.participant_of(p)),)], "о правке дат сказано не раз или не тому"
    assert w.events("subscription").of(EXPIRED) == []


def test_dates_in_another_offset_are_stored_in_the_store_zone_and_are_no_change(w):
    """Провод допускает любое смещение, база сравнивает моменты строками: тот же момент в `+00:00` — не
    правка, и в базе он в поясе хранения, как все."""
    p = subscribed(w, 700, "month")
    s = w.subscription.get(p)
    start, end = _at(s.start), _at(s.end)
    utc = ZoneInfo("UTC")
    with w.as_(1):
        got = w.subscription.dates_put(p, start.astimezone(utc).isoformat(), end.astimezone(utc).isoformat())
    after = w.subscription.get(p)
    assert (after.start, after.end) == (s.start, s.end), "момент записан в чужом поясе"
    assert (got.start, got.end) == (s.start, s.end), "ответ — не приведённые даты"
    assert w.events("subscription").of(CHANGED) == [], "владельцу сказано о правке, которой не было"


def test_dates_keep_the_kind(w):
    p = subscribed(w, 700, "year")
    now = w.clock.now()
    with w.as_(1):
        w.subscription.dates_put(p, moment(now), moment(now + timedelta(days=3)))
    assert w.subscription.get(p).kind == "year"


# ── дни объявления ───────────────────────────────────────────────────────────

def test_days_add_moves_each_end_and_every_call_is_a_new_grant(w):
    """Однократность — ключом идемпотентности вызова у диспетчера: своей отметки «уже начислено» модуль
    не держит, и намеренное такое же объявление в те же сутки начисляется."""
    a, b = subscribed(w, 700, "month", "A"), subscribed(w, 701, "month", "B")
    ends = {p: _at(w.subscription.get(p).end) for p in (a, b)}
    with w.as_(1):
        first = w.subscription.days_add([a, b], 3)
    assert [(x.profile, _at(x.new_end)) for x in first.plan] == [(p, ends[p] + timedelta(days=3)) for p in (a, b)]
    for p in (a, b):
        assert _at(w.subscription.get(p).end) - ends[p] == timedelta(days=3)
    with w.as_(1):
        w.subscription.days_add([a, b], 3)
    assert _at(w.subscription.get(a).end) - ends[a] == timedelta(days=6), "второе объявление молча не начислено"


def test_days_of_an_expired_profile_under_an_open_admin_pause_bring_access_back(w):
    """Истёк → блокировка с открытой приостановкой → дни объявления: сохранённый конец в будущем, статус
    «жива», `expiry` снята — после снятия блокировки доступ открыт."""
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    expire(w, p)
    w.subscription.pause_admin(p, 0)
    with w.as_(1):
        got = w.subscription.days_add([p], 7)
    assert got.plan[0].from_now is True
    s = w.subscription.get(p)
    assert (s.status, s.end_shown, s.pause.mode) == ("active", got.plan[0].new_end, "admin_open")
    assert "expiry" not in w.profile_reasons(p) and "expiry" not in w.reasons(d), "дни объявления не сняли истечение"
    w.subscription.resume_admin(p)
    assert w.subscription.get(p).status == "active" and w.reasons(d) == [], "после снятия блокировки доступ закрыт"


def test_days_of_an_expired_profile_count_from_today_and_unlimited_gets_nothing(w):
    e, u = subscribed(w, 700, "month", "E"), subscribed(w, 701, None, "U")
    expire(w, e)
    with w.as_(1):
        got = {x.profile: x for x in w.subscription.days_add([e, u], 3).plan}
    assert got[e].from_now is True and _at(got[e].new_end) == w.clock.now() + timedelta(days=3)
    assert got[u].unlimited is True and got[u].new_end is None
    assert w.subscription.get(u).end is None, "бессрочной подписке начислен срок"
    assert w.subscription.get(e).status == "active"


def test_days_add_tells_the_owners_nothing(w):
    p = subscribed(w, 700, "month")
    with w.as_(1):
        w.subscription.days_add([p], 3)
    assert not [e for e in w.events("subscription").of(EXTENDED) if any(t.role == "user" for t in e.to)], \
        "владельцу сказано о днях объявления — это слово самого объявления"


def test_days_plan_writes_nothing_and_orders_by_name(w):
    b, a = subscribed(w, 700, "month", "Bob"), subscribed(w, 701, "month", "alice")
    end = w.subscription.get(a).end
    plan = w.subscription.days_plan([b, a], 5)
    assert [x.profile for x in plan] == [a, b]
    assert w.subscription.get(a).end == end


def test_list_reads_many_in_the_admin_order_and_skips_unknown(w):
    b, a = subscribed(w, 700, "month", "Bob"), subscribed(w, 701, "month", "alice")
    assert [s.profile for s in w.subscription.list([b, a, 999])] == [a, b]
    assert w.users.admin().id not in [s.profile for s in w.subscription.list([b, a])]
