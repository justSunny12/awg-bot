"""Тихий пересчёт пределов (`recheck`) и следующий за ним обычный такт.

Правило — как пересчёт трафика после восстановления в 4.2.0: вместе с причиной исчерпания ставится
отметка сказанного (исчерпание устройства, исчерпание профиля); отметок предупреждений нет, профиль
администратора не трогается.

Расход набирается раньше, чем ставится предел: такт опроса судит пределы тем же ходом, что пишет счётчики, —
так стенд получает базу «как из копии», где счётчики выше предела, а причины и отметок ещё нет.

Цена ошибки: копия, снятая между опросом и пределами, после восстановления заставляет
первый обычный такт повторить уведомление об исчерпании, а при включённой добавке — выдать её со
словом «добавлено» профилю, который остаётся закрытым; либо тихий пересчёт глушит слово, которого ещё
не было (предупреждение, исчерпание по счётчикам не этого месяца, администратор).
"""
from __future__ import annotations

from ._make import GB

EXCEEDED, WARNING, BONUS = "evt_traffic_quota_exceeded", "evt_traffic_quota_warning", "evt_traffic_bonus_granted"


def _said(w, kind):
    return w.events("traffic").of(kind)


def _profile_over(make, bonus):
    w = make(settings={"limits.traffic_bonus_gb": bonus})
    w.tick("traffic.month_catchup")                       # как на старте: месяц счётчиков зафиксирован
    w.admin()
    p = w.user(700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    w.use(a, GB)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    return w, p, (a, b)


def test_after_recheck_an_exhausted_device_is_not_told_again(w):
    w.tick("traffic.month_catchup")
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 2 * GB)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.traffic.recheck([p])
    w.poll()
    w.poll()
    assert w.reasons(d) == ["traffic_device"]
    assert _said(w, EXCEEDED) == [], "после тихого пересчёта обычный такт повторил исчерпание устройства"


def test_after_recheck_a_closed_profile_gets_no_bonus_and_no_words(make):
    w, p, devs = _profile_over(make, bonus=5)
    w.traffic.recheck([p])
    w.poll()
    assert w.profile_reasons(p) == ["traffic_profile"]
    assert all(w.reasons(d) == ["traffic_profile"] for d in devs)
    u = w.traffic.month(p)
    assert (u.bonus, u.bonus_granted) == (0, False), "добавка выдана закрытому профилю"
    assert _said(w, BONUS) == [], "«добавлено» сказано профилю, который остался закрытым"
    assert _said(w, EXCEEDED) == []


def test_after_recheck_a_closed_profile_without_bonus_is_not_told_again(make):
    w, p, _ = _profile_over(make, bonus=0)
    w.traffic.recheck([p])
    w.poll()
    assert w.profile_reasons(p) == ["traffic_profile"] and _said(w, EXCEEDED) == []


def test_recheck_below_the_limit_marks_nothing_and_the_exhaustion_is_told_later(w):
    w.tick("traffic.month_catchup")
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB - 1)
    w.traffic.recheck([p])
    w.use(d, 1)
    w.poll()
    assert [e.variant for e in _said(w, EXCEEDED)] == ["device"]


def test_recheck_does_not_silence_the_warning(make):
    w = make(settings={"limits.traffic_warn_percent": 50})
    w.tick("traffic.month_catchup")
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 5 * GB)
    with w.as_(700):
        w.traffic.limit_device_put(d, 10 * GB)
    w.traffic.recheck([p])
    w.poll()
    assert [e.variant for e in _said(w, WARNING)] == ["device"], "тихий пересчёт заглушил предупреждение"


def test_recheck_on_counters_of_an_unmarked_month_marks_nothing(w):
    """Счётчики не этого месяца — ни причины, ни отметки: о новом исчерпании такт скажет."""
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 2 * GB)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.traffic.recheck([p])
    assert w.reasons(d) == []
    w.poll()
    assert w.reasons(d) == ["traffic_device"] and [e.variant for e in _said(w, EXCEEDED)] == ["device"]


def test_recheck_leaves_the_admin_to_the_ordinary_tick(w):
    w.tick("traffic.month_catchup")
    a = w.admin()
    d = w.dev(a)
    w.use(d, 2 * GB)
    with w.as_(1):
        w.traffic.limit_device_put(d, GB)
    w.traffic.recheck([a])
    w.poll()
    assert w.reasons(d) == []
    assert [e.variant for e in _said(w, EXCEEDED)] == ["admin_device"], "тихий пересчёт заглушил слово администратору"


def test_recheck_marks_only_the_profiles_asked(w):
    w.tick("traffic.month_catchup")
    p, q = w.user(700), w.user(800)
    dp, dq = w.dev(p), w.dev(q)
    for d in (dp, dq):
        w.use(d, 2 * GB)
    for who, d in ((700, dp), (800, dq)):
        with w.as_(who):
            w.traffic.limit_device_put(d, GB)
    w.traffic.recheck([p])
    w.poll()
    assert [e.fields["device"]["id"] for e in _said(w, EXCEEDED)] == [dq]
