"""Месячный сброс и такты модуля: один раз на месяц, догон пропущенного, расписание в поясе показа.

Цена ошибки: второй сброс того же месяца ещё раз обнуляет счётчики и рассылает «трафик обнулён»; сброс,
пропущенный простоем, не наступает до следующего месяца — закрытые пределом устройства
стоят закрытыми; сброс по поясу хранения вместо пояса показа наступает на два часа раньше или позже
полуночи пользователя; причины по трафику переживают новый месяц.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.kernel.sched import Every, Monthly
from awgbot.proto.eventq import To

from ._make import GB, ZONE

RESET = "evt_traffic_month_reset"
OFF = {"limits.traffic_bonus_gb": 0}


def _closed_device(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)
    w.poll()
    assert w.reasons(d) == ["traffic_device"]
    return p, d


def test_the_month_is_reset_once(w):
    p, d = _closed_device(w)
    w.new_month()
    assert w.month(d) == (0, 0), "месячные счётчики не обнулены"
    assert w.reasons(d) == [], "причина по трафику пережила новый месяц"
    w.use(d, 100)
    w.tick("traffic.month")
    assert w.month(d) == (100, 0), "второй такт того же месяца обнулил счётчики"
    assert len(w.events("traffic").of(RESET)) == 1, "о сбросе сказано не один раз"


def test_an_older_month_is_not_reset_after_a_newer_one(w):
    """Часы вернулись в прошлый месяц (смена пояса на западный в первые часы 1-го числа) — сброса нет."""
    _, d = _closed_device(w)
    w.new_month()
    w.new_month()                                         # отметка — март; 1 марта 01:00 по поясу показа (UTC+5)
    w.use(d, 100)
    w.conf("traffic").tz_put("Europe/Moscow")             # по новому поясу ещё 28 февраля
    w.tick("traffic.month")
    assert w.month(d) == (100, 0), "прошлый месяц сброшен после нового"


def test_the_reset_keeps_the_period_counters(w):
    """Период подписки — не месяц: его счётчики обнуляет продление, а не начало месяца."""
    _, d = _closed_device(w)
    w.new_month()
    assert w.traffic.of_device(d).period.rx == GB


def test_the_reset_clears_the_bonus_and_the_profile_closure(make):
    w = make(settings={"limits.traffic_bonus_gb": 5})
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(d, 7 * GB)
    w.poll()
    w.poll()
    assert w.reasons(d) == ["traffic_profile"]
    w.new_month()
    u = w.traffic.month(p)
    assert (u.bonus, u.bonus_granted) == (0, False), "добавка закрытого месяца перешла в новый"
    assert w.profile_reasons(p) == [] and w.reasons(d) == []


def test_after_the_reset_the_exhaustion_is_told_again(w):
    _, d = _closed_device(w)
    w.new_month()
    w.use(d, GB)
    w.poll()
    assert len(w.events("traffic").of("evt_traffic_quota_exceeded")) == 2, "отметки сказанного пережили сброс"


def test_the_reset_tells_the_owner_and_the_holder(w):
    p = w.user(700)
    own, d = w.dev(p, "Own"), w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(own, GB)
        w.traffic.limit_device_put(d, GB)
    w.hand(d, 700, 800)
    w.new_month()
    roles = {t.role for e in w.events("traffic").of(RESET) for t in e.to}
    assert roles == {"user", "holder"}
    holder_part = w.users.get(w.devices.get(d).holder).participant
    assert To("holder", holder_part) in {t for e in w.events("traffic").of(RESET) for t in e.to}
    to_owner = [e for e in w.events("traffic").of(RESET) if To("user", w.participant_of(p)) in e.to]
    assert [x["id"] for e in to_owner for x in e.fields["devices"]] == [own], "владельцу названо переданное устройство"


def test_the_owner_without_limits_of_his_own_hears_nothing(w):
    """Владельцу — только если у профиля есть предел или свои (не переданные) устройства с пределом."""
    p = w.user(700)
    w.dev(p, "Free")
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.hand(d, 700, 800)
    w.user(701, "NoLimits")
    w.new_month()
    assert {t.role for e in w.events("traffic").of(RESET) for t in e.to} == {"holder"}


# ── такты ────────────────────────────────────────────────────────────────────

def test_the_poll_job_runs_every_poll_period_at_start_without_jitter(make):
    w = make(settings={"app.scheduler.traffic_poll_minutes": 7})
    job = w.job("traffic.poll")
    when = job.when() if callable(job.when) else job.when
    assert when == Every(7 * 60)
    assert (job.at_start, job.jitter, job.network, job.acts) == (True, 0, False, "")
    assert "app.scheduler.traffic_poll_minutes" in {d.key for d in job.rethink}


def test_the_month_job_follows_the_reset_day_and_hour_and_runs_late(make):
    w = make(settings={"app.scheduler.monthly_reset_day": 3, "app.scheduler.monthly_reset_hour": 4})
    job = w.job("traffic.month")
    when = job.when() if callable(job.when) else job.when
    assert when == Monthly(3, 4)
    assert (job.late, job.acts) == ("run", "decision"), "сброс месяца пропускается при опоздании"
    assert {d.key for d in job.rethink} == {"app.scheduler.monthly_reset_day", "app.scheduler.monthly_reset_hour"}


def test_the_catch_up_job_is_hourly_with_jitter_at_start(w):
    job = w.job("traffic.month_catchup")
    when = job.when() if callable(job.when) else job.when
    assert when == Every(3600)
    assert (job.jitter, job.late, job.at_start, job.acts) == (600, "run", True, "decision")


def test_the_poll_job_polls_then_judges_the_limits(w):
    """Порядок «опрос → пределы»: исчерпание видно тем же тактом, что и расход."""
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.counters(d, 0, 0)
    w.tick("traffic.poll")
    w.counters(d, GB, 0)
    w.tick("traffic.poll")
    assert w.reasons(d) == ["traffic_device"], "такт опроса не судит пределы после записи счётчиков"


def test_the_first_month_run_only_fixes_the_month(w):
    _, d = _closed_device(w)
    w.tick("traffic.month")
    assert w.month(d) == (GB, 0), "первый запуск на пустой отметке обнулил счётчики"
    assert w.events("traffic").of(RESET) == []


def test_a_missed_reset_is_caught_up_once(w):
    _, d = _closed_device(w)
    w.tick("traffic.month")                               # отметка — январь
    w.clock.set(datetime(2026, 2, 3, 12, 0, tzinfo=ZoneInfo(ZONE)))
    w.tick("traffic.month_catchup")
    w.tick("traffic.month_catchup")
    assert w.month(d) == (0, 0) and w.reasons(d) == [], "пропущенный сброс не догнан"
    assert len(w.events("traffic").of(RESET)) == 1, "догон сбросил месяц не один раз"


def test_the_month_tick_meeting_the_catch_up_resets_the_month_once(w):
    """Такт и догон сошлись: догон прошёл свою сверку отметки, а пока он читает назначенный день, такт месяца
    сбросил месяц, и расход пошёл заново. Догон, дойдя до сброса, сверяет отметку ещё раз под замком записи —
    второго обнуления и второго «трафик обнулён» нет."""
    _, d = _closed_device(w)
    w.tick("traffic.month")                               # отметка — январь
    w.clock.set(datetime(2026, 2, 3, 12, 0, tzinfo=ZoneInfo(ZONE)))
    conf = w.conf("traffic")
    read = conf.get
    met: list[bool] = []

    def get(decl):
        if decl.key == "app.scheduler.monthly_reset_day" and not met:
            met.append(True)
            w.tick("traffic.month")
            w.use(d, 100)
        return read(decl)
    conf.get = get
    w.tick("traffic.month_catchup")
    assert met, "догон не дошёл до назначенного дня — тест не про то"
    assert w.month(d) == (100, 0), "догон сбросил месяц второй раз"
    assert len(w.events("traffic").of(RESET)) == 1, "о сбросе сказано дважды"


@pytest.mark.parametrize("hour, reset", [(23, False), (0, True)], ids=["before_local_midnight", "after_local_midnight"])
def test_the_month_starts_at_the_local_midnight_not_the_storage_one(w, hour, reset):
    """1-е число 00:00 по поясу показа (UTC+5) — 31-е 22:00 по поясу хранения (UTC+3)."""
    _, d = _closed_device(w)
    w.tick("traffic.month")
    at = datetime(2026, 1, 31, 23, 30, tzinfo=ZoneInfo(ZONE)) if hour == 23 else \
        datetime(2026, 2, 1, 0, 30, tzinfo=ZoneInfo(ZONE))
    w.clock.set(at)
    w.tick("traffic.month_catchup")
    assert (w.month(d) == (0, 0)) is reset, "начало месяца посчитано не в поясе показа"


def test_the_profile_closure_ends_with_the_month_through_the_tick(make):
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(d, GB)
    w.poll()
    w.tick("traffic.month")
    w.clock.set(datetime(2026, 2, 1, 1, 0, tzinfo=ZoneInfo(ZONE)))
    w.tick("traffic.month")
    assert w.profile_reasons(p) == [] and w.reasons(d) == []
