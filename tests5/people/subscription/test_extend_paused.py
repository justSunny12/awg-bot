"""Продление на идущей приостановке: приостановка остаётся, замороженный конец сдвигается; «продлить, потом
снять» и «снять, потом продлить» в один момент дают один конец.

Цена ошибки: продление снимает приостановку (пользователь, приостановивший подписку, вдруг снова платит
днями) или при открытой приостановке администратора отказывает (раньше — `open_pause`); порядок нажатий
администратора меняет конец срока на дни; продление на приостановке возвращает доступ держателям,
хотя приостановка идёт; счёт приостановки после продления теряет или дублирует взятые дни.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

import pytest

from ..traffic._make import ZONE, calendar
from ._make import expire, subscribed

EXTENDED = "evt_subscription_extended"


def _at(s) -> datetime:
    return datetime.fromisoformat(s)


def _paused(w, mode: str, kind: str = "year"):
    p = subscribed(w, 700, kind)
    if mode == "user":
        with w.as_(700):
            w.subscription.pause(p, 6)
    else:
        w.subscription.pause_admin(p, 6 if mode == "admin_fixed" else 0)
    w.clock.shift(days=2, hours=3)                         # приостановка идёт: три дня по факту
    return p


@pytest.mark.parametrize("keep", [False, True], ids=["fresh", "keep_remainder"])
@pytest.mark.parametrize("mode", ["user", "admin_fixed", "admin_open"])
def test_extend_then_resume_equals_resume_then_extend(make, mode, keep):
    a, b = make("a"), make("b")
    pa, pb = _paused(a, mode), _paused(b, mode)
    with a.as_(1):
        a.subscription.extend(pa, "month", keep)
        a.subscription.resume(pa)
    with b.as_(1):
        b.subscription.resume(pb)
        b.subscription.extend(pb, "month", keep)
    sa, sb = a.subscription.get(pa), b.subscription.get(pb)
    assert sa.end == sb.end, f"{mode}: порядок «продлить/снять» в один момент дал разные концы"
    assert sa.pause_balance == sb.pause_balance, f"{mode}: счёт приостановки зависит от порядка"


@pytest.mark.parametrize("mode", ["user", "admin_fixed", "admin_open"])
def test_extend_keeps_the_pause_and_its_reason(w, mode):
    p = _paused(w, mode)
    d = w.dev(p)
    before = w.subscription.get(p).pause
    with w.as_(1):
        w.subscription.extend(p, "month", False)
    s = w.subscription.get(p)
    assert s.pause is not None, "продление сняло приостановку"
    assert (s.pause.mode, s.pause.since, s.pause.reserved_days) == (before.mode, before.since, before.reserved_days)
    assert "paused" in w.profile_reasons(p) and "paused" in w.reasons(d)


def test_extend_on_an_open_admin_pause_is_allowed_and_resume_adds_its_days(w):
    """Раньше — `failed{open_pause}`: продление при открытой приостановке администратора разрешено.
    У открытой приостановки `end_shown` — сохранённый (замороженный) конец; снятие прибавляет к нему
    её дни по факту от начала приостановки (сутки, округление вверх)."""
    p = _paused(w, "admin_open")                           # идёт 2 сут 3 ч — три дня по факту
    extended_at = w.clock.now()
    with w.as_(1):
        got = w.subscription.extend(p, "month", False)
    s = w.subscription.get(p)
    assert s.end is None and got.end == s.end_shown, "у открытой приостановки конец записан или ответ не по карточке"
    frozen, since = _at(s.end_shown), _at(s.pause.since)
    assert frozen + timedelta(days=3) == calendar(ZONE)(extended_at, "month"), \
        "конец «если снять сейчас» — не месяц от продления"
    w.clock.shift(days=4)
    with w.as_(1):
        w.subscription.resume(p)
    days = math.ceil((w.clock.now() - since) / timedelta(days=1))
    assert _at(w.subscription.get(p).end) == frozen + timedelta(days=days), \
        "время приостановки после продления не сдвинуло конец"


def test_the_paused_profile_offers_its_kinds(w):
    p = _paused(w, "admin_open")
    assert w.subscription.extend_kinds(p) == ["day", "week", "month", "year"], "идущая приостановка сузила перечень"
    assert w.subscription.get(p).pause.frozen_s > 0


def test_extend_on_a_pause_tells_the_owner_but_not_the_holders(w):
    p = _paused(w, "user")
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.events("subscription").clear()
    with w.as_(1):
        w.subscription.extend(p, "month", False)
    roles = {t.role for e in w.events("subscription").of(EXTENDED) for t in e.to}
    assert roles == {"user"}, "держателям сказано «доступ вернулся» на идущей приостановке"


def test_an_expired_paused_profile_drops_expiry_but_stays_closed(w):
    """Истёкшую подписку администратор приостановил с блокировкой; продление снимает `expiry`, `paused` остаётся."""
    p = subscribed(w, 700, "year")
    d = w.dev(p)
    expire(w, p)
    w.subscription.pause_admin(p, 0)
    with w.as_(1):
        w.subscription.extend(p, "month", False)
    assert w.subscription.get(p).status == "active"
    assert "expiry" not in w.reasons(d) and "paused" in w.reasons(d), "на приостановке продление вернуло доступ"
