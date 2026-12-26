"""Такт сроков: истечение, предупреждения заранее по ступеням, отсрочка, сверка без слов.

Цена ошибки: истёкшая подписка не закрывает доступ или закрывает его каждый такт со словами заново;
человеку приходят все пропущенные предупреждения разом или ни одного; месячной подписке приходит
предупреждение «за 30 дней» в первый же день; отсрочку предлагают второй раз за период или не годовой
подписке; администратор не узнаёт о взятой отсрочке либо узнаёт, выключив это.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from awgbot.agent.kernel.sched import Every
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ..traffic._make import moment
from ._make import expire, subscribed

EXPIRED, SOON, GRACE = "evt_subscription_expired", "evt_subscription_expires_soon", "evt_subscription_grace_taken"
STEPS = {"subscription.notify_thresholds_minutes": [(4320, "DUMMY-3d"), (1440, "DUMMY-1d"), (60, "DUMMY-1h")]}


def _at(s) -> datetime:
    return datetime.fromisoformat(s)


def _left(w, profile):
    return _at(w.subscription.get(profile).end) - w.clock.now()


def test_an_ended_subscription_expires_once_and_closes_access(w):
    p = subscribed(w, 700, "week")
    d = w.dev(p)
    w.clock.shift(days=7, minutes=1)
    assert w.subscription.get(p).status == "expired", "истёкшая по часам подписка читается живой до такта"
    w.tick("subscription.expiry")
    assert w.profile_reasons(p) == ["expiry"] and w.reasons(d) == ["expiry"]
    w.tick("subscription.expiry")
    assert w.profile_reasons(p) == ["expiry"] and w.reasons(d) == ["expiry"]
    got = w.events("subscription").of(EXPIRED)
    assert To("user", w.participant_of(p)) in {t for e in got for t in e.to}
    assert len([e for e in got if To("user", w.participant_of(p)) in e.to]) == 1, "владельцу об истечении не один раз"


def test_the_expiry_reaches_the_holder_of_a_lent_device(w):
    p = subscribed(w, 700, "week")
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.clock.shift(days=7, minutes=1)
    w.tick("subscription.expiry")
    assert "holder" in {t.role for e in w.events("subscription").of(EXPIRED) for t in e.to}


def test_recheck_expires_without_words(w):
    p = subscribed(w, 700, "week")
    w.clock.shift(days=8)
    w.subscription.recheck([p])
    assert w.events("subscription").of(EXPIRED) == []
    assert w.profile_reasons(p) == ["expiry"]


def test_an_unlimited_and_a_live_subscription_do_not_expire(w):
    u, live = subscribed(w, 700, None, "U"), subscribed(w, 701, "year", "L")
    w.clock.shift(days=30)
    w.tick("subscription.expiry")
    assert w.profile_reasons(u) == [] and w.profile_reasons(live) == []
    assert w.events("subscription").of(EXPIRED) == []


def test_the_new_device_of_an_expired_profile_is_closed(w):
    p = subscribed(w, 700, "week")
    w.clock.shift(days=8)
    w.tick("subscription.expiry")
    assert w.reasons(w.dev(p, "New")) == ["expiry"], "устройство, рождённое в истёкшем профиле, открыто"


def test_the_admins_own_profile_is_told_once_as_to_the_admin(make):
    """Пользователь с подпиской стал администратором: слово владельцу легло бы вторым в тот же чат, а его кнопку у
    администратора никто не разбирает."""
    w = make(settings=STEPS)
    a = w.users.admin().id
    w.subscription.start(a, "month")
    owner = w.participant_of(a)
    w.clock.set(_at(w.subscription.get(a).end) - timedelta(days=3))
    w.tick("subscription.expiry")
    w.clock.shift(days=4)
    w.tick("subscription.expiry")
    for name in (SOON, EXPIRED):
        got = w.events("subscription").of(name)
        assert [list(e.actions) for e in got] == [["do:extend"]], name
        assert all(t != To("user", owner) for e in got for t in e.to), name


# ── предупреждения ───────────────────────────────────────────────────────────

def test_a_threshold_warns_once(make):
    w = make(settings=STEPS)
    p = subscribed(w, 700, "month")
    w.clock.set(_at(w.subscription.get(p).end) - timedelta(days=3))
    w.tick("subscription.expiry")
    w.clock.shift(minutes=10)
    w.tick("subscription.expiry")
    got = w.events("subscription").of(SOON)
    assert [e.fields.get("label") for e in got if To("user", w.participant_of(p)) in e.to] == ["DUMMY-3d"]
    assert w.subscription.get(p).warned is True


def test_an_overslept_threshold_carries_the_remainder_not_its_label(make):
    """Такт пришёл позже порога: подпись порога соврала бы — слова по остатку `left` строит показ."""
    w = make(settings=STEPS)
    p = subscribed(w, 700, "month")
    w.clock.set(_at(w.subscription.get(p).end) - timedelta(days=2, hours=12))
    w.tick("subscription.expiry")
    got = [e for e in w.events("subscription").of(SOON) if To("user", w.participant_of(p)) in e.to]
    assert [(e.fields.get("label"), e.fields["left"]) for e in got] == [("", (2 * 24 + 12) * 3600)]


def test_several_overslept_thresholds_tell_only_the_strictest(make):
    w = make(settings=STEPS)
    p = subscribed(w, 700, "month")
    w.clock.set(_at(w.subscription.get(p).end) - timedelta(minutes=30))
    w.tick("subscription.expiry")
    w.tick("subscription.expiry")
    owner = To("user", w.participant_of(p))
    told = [(e.fields.get("label"), e.fields["left"]) for e in w.events("subscription").of(SOON) if owner in e.to]
    assert told == [("", 30 * 60)], "о пропущенных порогах сказано не одним, самым строгим"


def test_thresholds_not_shorter_than_the_period_are_not_sent(make):
    """Месячной подписке не говорят «осталось 30 дней» в первый же день."""
    w = make(settings={"subscription.notify_thresholds_minutes": [(43200, "DUMMY-30d")]})
    p = subscribed(w, 700, "month")
    w.clock.shift(days=1)
    w.tick("subscription.expiry")
    assert w.events("subscription").of(SOON) == []
    assert w.subscription.get(p).warned is False


def test_the_warnings_start_over_after_extend(make):
    w = make(settings=STEPS)
    p = subscribed(w, 700, "month")
    w.clock.set(_at(w.subscription.get(p).end) - timedelta(days=2))
    w.tick("subscription.expiry")
    with w.as_(1):
        w.subscription.extend(p, "month", False, notify=False)
    assert w.subscription.get(p).warned is False, "отметки порогов прошлого периода пережили продление"
    w.clock.set(_at(w.subscription.get(p).end) - timedelta(days=2))
    w.tick("subscription.expiry")
    assert len([e for e in w.events("subscription").of(SOON) if To("user", w.participant_of(p)) in e.to]) == 2


def test_recheck_marks_crossed_thresholds_silently_and_expires(make):
    w = make(settings=STEPS)
    a, b = subscribed(w, 700, "week", "A"), subscribed(w, 701, "year", "B")
    w.clock.shift(days=8)
    w.subscription.recheck([a, b])
    assert w.subscription.get(a).status == "expired" and w.profile_reasons(a) == ["expiry"]
    assert w.events("subscription").of(EXPIRED) == [] and w.events("subscription").of(SOON) == []


def test_recheck_puts_expiry_on_an_expired_profile_whose_reason_was_lost(w):
    """Слияние копии другой линии: статус «истекла», а причины нет — устройство истёкшего профиля открыто."""
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    expire(w, p)
    w.blocks.profile_put(p, "expiry", False)
    w.blocks.device_put(d, "expiry", False)
    w.tick("subscription.expiry")
    assert w.reasons(d) == [], "обычный такт сверяет причину — тест не про то"
    w.subscription.recheck([p])
    assert w.profile_reasons(p) == ["expiry"] and w.reasons(d) == ["expiry"], "сверка не закрыла истёкший профиль"
    assert w.events("subscription").of(EXPIRED) == []


def test_recheck_takes_expiry_off_a_live_profile(w):
    p = subscribed(w, 700, "month")
    d = w.dev(p)
    w.blocks.profile_put(p, "expiry", True)
    w.blocks.device_put(d, "expiry", True)
    w.subscription.recheck([p])
    assert w.profile_reasons(p) == [] and w.reasons(d) == [], "сверка оставила истечение живому профилю"
    assert w.subscription.get(p).status == "active"


def test_expiring_lists_the_closest_first(w):
    far, near = subscribed(w, 700, "month", "Far"), subscribed(w, 701, "week", "Near")
    w.clock.shift(days=6)
    got = w.subscription.expiring()
    ids = [x.profile for x in got]
    assert near in ids and (far not in ids or ids.index(near) < ids.index(far))
    # срок — тот же, что в карточке: собранный из остатка, он уходил на минуту назад
    assert next(x.end for x in got if x.profile == near) == w.subscription.get(near).end


def test_the_expiry_job_is_local_at_start_and_writes_decisions(make):
    w = make(settings={"app.scheduler.expiry_check_minutes": 15})
    job = w.job("subscription.expiry")
    when = job.when() if callable(job.when) else job.when
    assert when == Every(15 * 60)
    assert (job.at_start, job.jitter, job.network, job.acts) == (True, 0, False, "decision")


def test_the_expiry_job_runs_the_pause_tick_too(w):
    p = subscribed(w, 700, "year")
    w.subscription.pause_admin(p, 1)
    w.clock.shift(days=1, minutes=1)
    w.tick("subscription.expiry")
    assert w.subscription.get(p).pause is None, "такт сроков не снял срочную приостановку"


# ── отсрочка ─────────────────────────────────────────────────────────────────

def _near_end(w, kind="year", tg=700, name="Ann"):
    p = subscribed(w, tg, kind, name)
    w.clock.set(_at(w.subscription.get(p).end) - timedelta(hours=20))
    return p


def test_the_grace_moves_the_end_by_the_setting_once_a_period(make):
    w = make(settings={"grace.grace_days": 10})
    p = _near_end(w)
    end = _at(w.subscription.get(p).end)
    assert w.subscription.get(p).grace.offer_days == 10
    with w.as_(700):
        got = w.subscription.grace_take(p)
    assert got.days == 10 and _at(got.until) == end + timedelta(days=10)
    s = w.subscription.get(p)
    assert (s.grace.used, s.grace.offer_days) == (True, 0) and s.grace.debt_s > 0
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.grace_take(p)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_offer"), "отсрочка взята дважды за период"


def test_the_grace_is_only_for_a_yearly_subscription(w):
    p = _near_end(w, "month")
    assert w.subscription.get(p).grace.offer_days == 0
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.grace_take(p)
    assert e.value.data.get("why") == "no_offer"


def test_the_admin_hears_of_the_grace_taken_by_the_owner(w):
    p = _near_end(w)
    with w.as_(700):
        w.subscription.grace_take(p)
    got = w.events("subscription").of(GRACE)
    assert [(e.fields["profile"]["id"], {t.role for t in e.to}) for e in got] == [(p, {"admin"})]
    assert got[0].fields["days"] == 14


def test_the_admin_is_not_told_of_his_own_grace_or_when_switched_off(make):
    w = make(settings={"notifications.client_events.grace": False})
    p = _near_end(w)
    with w.as_(700):
        w.subscription.grace_take(p)
    assert w.events("subscription").of(GRACE) == []
    v = make("b")
    q = _near_end(v)
    with v.as_(1):
        v.subscription.grace_take(q)
    assert v.events("subscription").of(GRACE) == [], "администратору сказано о его же действии"


def test_the_grace_offer_comes_with_the_warning_to_a_yearly_owner(make):
    w = make(settings=STEPS)
    p = subscribed(w, 700, "year")
    w.clock.set(_at(w.subscription.get(p).end) - timedelta(hours=20))
    w.tick("subscription.expiry")
    variants = {e.variant for e in w.events("subscription").of(SOON) if To("user", w.participant_of(p)) in e.to}
    assert variants == {"grace_offer"}


def test_dates_put_on_an_open_admin_pause_edits_the_kept_end(w):
    p = subscribed(w, 700, "year")
    w.subscription.pause_admin(p, 0)
    new = moment(w.clock.now() + timedelta(days=100))
    with w.as_(1):
        w.subscription.dates_put(p, moment(w.clock.now()), new)
    s = w.subscription.get(p)
    assert (s.end, s.end_shown, s.pause.mode) == (None, new, "admin_open"), "правка дат на открытой приостановке"
