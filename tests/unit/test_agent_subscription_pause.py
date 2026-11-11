"""Модуль подписок агента: приостановка (вход, выход, по коду, по сроку) и такт
сроков — на стенде с подставными соседями.

Цена ошибки: код выхода, попавший в чтение подписки, — его видит кто угодно с
правом чтения; владелец, снявший приостановку администратора, — обход ручной
блокировки; причина `paused` на профиле, поставленная маской из прочитанного, —
потеря чужой причины; такт, говорящий о каждом проспанном пороге, — простыня
уведомлений; такт, продлевающий жизнь истёкшему, — бесплатный доступ.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.subscription.model import ADMIN_PAUSE, NO_PAUSE, NO_PROFILE, NOT_PAUSED, Tell
from awgbot.proto.errors import ApiError
from tests.substand import DAY, Stand

pytestmark = pytest.mark.unit


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


# ── вход владельца ───────────────────────────────────────────────────────────

def test_pause_reserves_days_shifts_the_end_and_marks_the_profile_in_its_write(stand):
    stand.profile(1, "a", kind="year", days=30, balance=10, devices=(10, 11), held={10: 70})
    end0 = stand.end(1)
    got = stand.sub.pause(1, 4)
    assert got.reserved_days == 4 and got.code == "DUMMY001"
    assert stand.end(1) == end0 + timedelta(days=4)
    p = stand.row("client_pause", 1)
    assert (p["pause_mode"], p["pause_balance_days"], p["resume_code"]) == ("user", 6, "DUMMY001")
    # причина на профиле — той же транзакцией, на устройствах — после неё
    assert ("profile_mark", 1, "paused", True, True) in stand.calls
    assert [c for c in stand.calls if c[0] == "device_put"] == [("device_put", 10, "paused", True, False),
                                                                ("device_put", 11, "paused", True, False)]
    assert got.tell == [Tell(to="holder", what="pause_started", profile=1, device=10)]


def test_the_code_is_only_in_the_answer_of_the_entry(stand):
    stand.profile(1, "a", kind="year", days=30, balance=10)
    code = stand.sub.pause(1, 2).code
    assert code not in repr(stand.sub.get(1))


@pytest.mark.parametrize("days, want", [(None, 7), (100, 7), (3, 3)])
def test_pause_takes_at_most_the_balance(stand, days, want):
    stand.profile(1, "a", kind="month", days=30, balance=7)
    assert stand.sub.pause(1, days).reserved_days == want


@pytest.mark.parametrize("case", ["paused", "marked", "empty", "never", "service"])
def test_pause_refusals_write_nothing(stand, case):
    stand.profile(1, "a", kind="never" if case == "never" else "year", days=None if case == "never" else 30,
                  balance=0 if case == "empty" else 10, service=case == "service")
    if case == "paused":
        stand.sub.pause(1, 1)
    if case == "marked":
        stand.profile_reasons[1] = {"paused"}               # причина стоит, а строки нет — не входить второй раз
    before, calls = stand.dump(), len(stand.calls)
    with pytest.raises(ApiError) as e:
        stand.sub.pause(1, 2)
    assert _why(e) == ("failed", NO_PAUSE)
    assert stand.dump() == before and len(stand.calls) == calls


def test_pause_of_an_unknown_profile(stand):
    with pytest.raises(ApiError) as e:
        stand.sub.pause(99)
    assert _why(e) == ("failed", NO_PROFILE)


# ── приостановка администратора ──────────────────────────────────────────────

def test_admin_pause_fixed_and_open(stand):
    stand.profile(1, "a", days=10, balance=3)
    stand.profile(2, "b", days=10)
    end1, end2 = stand.end(1), stand.row("client_subscription", 2)["period_end"]
    assert stand.sub.pause_admin(1, 5) == 5 and stand.end(1) == end1 + timedelta(days=5)
    assert stand.row("client_pause", 1)["pause_balance_days"] == 3      # счёт владельца не тронут
    assert stand.sub.pause_admin(2, 0) == 0 and stand.end(2) is None
    assert stand.row("client_pause", 2)["pause_saved_end"] == end2
    assert stand.sub.pause_admin(1, 3) == 0                              # уже приостановлен
    assert stand.calls == []                                            # причины ставит модуль блокировок


# ── выход ────────────────────────────────────────────────────────────────────

def test_resume_returns_unused_days_and_opens_only_fully_unblocked_devices(stand):
    stand.profile(1, "a", kind="year", days=30, balance=10, devices=(10, 11), held={10: 70, 11: 71})
    end0 = stand.end(1)
    stand.sub.pause(1, 6)
    stand.device_reasons[11].add("admin_silent")
    stand.tick(DAY + 60)                                                # пошёл второй день
    got = stand.sub.resume(1)
    assert got.days == 2 and stand.end(1) == end0 + timedelta(days=2)
    p = stand.row("client_pause", 1)
    assert (p["pause_active_since"], p["pause_used_days"], p["pause_balance_days"], p["resume_code"]) == (
        None, 2, 8, None)
    assert stand.count("client_pause_histories", 1) == 1
    assert ("profile_mark", 1, "paused", False, True) in stand.calls
    assert got.tell == [Tell(to="holder", what="pause_ended", profile=1, device=10)]


def test_resume_without_a_pause(stand):
    stand.profile(1, "a", days=5)
    with pytest.raises(ApiError) as e:
        stand.sub.resume(1)
    assert _why(e) == ("failed", NOT_PAUSED)


@pytest.mark.parametrize("days", [3, 0])
def test_the_owner_does_not_lift_an_admin_pause(stand, days):
    stand.profile(1, "a", days=10)
    stand.sub.pause_admin(1, days)
    before = stand.dump()
    stand.actor, stand.roles = "telegram:500", ["user"]
    with pytest.raises(ApiError) as e:
        stand.sub.resume(1)
    assert _why(e) == ("denied", ADMIN_PAUSE) and stand.dump() == before


@pytest.mark.parametrize("actor, roles", [("telegram:1", ["admin", "user"]), (None, [])])
def test_the_admin_and_the_own_process_lift_an_admin_pause(stand, actor, roles):
    stand.profile(1, "a", days=10)
    end0 = stand.row("client_subscription", 1)["period_end"]
    stand.sub.pause_admin(1, 0)
    stand.tick(DAY // 2)
    stand.actor, stand.roles = actor, roles
    got = stand.sub.resume(1)
    assert got.days == 1 and stand.end(1) is not None
    assert stand.row("client_pause", 1)["pause_saved_end"] is None and got.end != end0


def test_the_owner_lifts_his_own_pause(stand):
    stand.profile(1, "a", kind="year", days=30, balance=5)
    stand.sub.pause(1, 2)
    stand.tick(60)                                                      # начатый день — целый
    stand.actor, stand.roles = "telegram:500", ["user"]
    assert stand.sub.resume(1).days == 1


# ── по коду из письма ────────────────────────────────────────────────────────

def test_resume_by_code_is_one_time_and_only_for_the_owner_pause(stand):
    stand.profile(1, "a", kind="year", days=30, balance=5)
    stand.profile(2, "b", days=30)
    code = stand.sub.pause(1, 3).code
    stand.sub.pause_admin(2, 2)
    assert stand.sub.code_live()
    assert stand.sub.resume_by_code("WRONG123") is None
    got = stand.sub.resume_by_code(f"  {code} ")
    assert got is not None and got.tell[-1] == Tell(to="owner", what="pause_ended_by_code", profile=1, days=got.days)
    assert stand.sub.resume_by_code(code) is None                       # второе письмо — уже ничего
    assert not stand.sub.code_live()


# ── такт приостановок ────────────────────────────────────────────────────────

def test_pause_tick_lifts_due_fixed_ones_and_leaves_the_open_and_the_young(stand):
    stand.profile(1, "a", kind="year", days=30, balance=5)
    stand.profile(2, "b", days=30)
    stand.profile(3, "c", days=30)
    stand.profile(4, "d", kind="year", days=30, balance=9)
    stand.sub.pause(1, 2)
    stand.sub.pause_admin(2, 2)
    stand.sub.pause_admin(3, 0)
    stand.sub.pause(4, 9)
    stand.tick(2 * DAY)
    got = stand.sub.pause_tick()
    assert [r.profile for r in got] == [1, 2]
    assert got[0].tell == [Tell(to="owner", what="pause_auto_ended", profile=1, days=2, end=got[0].end)]
    assert got[1].tell == []                                            # администратору такт ничего не говорит
    assert stand.row("client_pause_histories", 1)["close_reason"] == "auto"
    assert stand.sub.get(3).pause is not None and stand.sub.get(4).pause is not None


# ── такт сроков ──────────────────────────────────────────────────────────────

def test_expiry_tick_expires_under_its_lock_and_tells_in_order(stand):
    stand.profile(1, "a", days=-0.01, devices=(10, 11), held={11: 70})
    stand.profile(2, "b", days=-1, status="expired")
    stand.profile(3, "c", days=-1, active=False)                        # код не принят — сроки не идут
    got = stand.sub.expiry_tick()
    assert got.expired == [1] and stand.row("client_subscription", 1)["status"] == "expired"
    assert got.tell == [Tell(to="owner", what="expired", profile=1), Tell(to="admin", what="expired", profile=1),
                        Tell(to="holder", what="access_stopped", profile=1, device=11)]
    assert {c[:4] for c in stand.calls} == {("profile_put", 1, "expiry", True), ("device_put", 10, "expiry", True),
                                             ("device_put", 11, "expiry", True)}
    assert all(c[4] for c in stand.calls)
    assert stand.row("client_subscription", 3)["status"] == "active"


def test_a_quiet_expiry_tick_commits_nothing(stand):
    stand.profile(1, "a", days=-1, status="expired")
    stand.profile(2, "b", kind="year", days=200)
    before = stand.kernel.commits
    assert stand.sub.expiry_tick().tell == [] and stand.kernel.commits == before


def test_overslept_thresholds_tell_once_and_mark_all(stand):
    stand.profile(1, "a", kind="year", days=0.5, start_days_ago=365)
    got = stand.sub.expiry_tick()
    left = 12 * 60
    # достигнуты все четыре порога разом — в факте самый строгий (сутки), а осталось меньше него
    assert got.tell == [Tell(to="owner", what="expiring", profile=1, minutes=left, threshold=1440, grace_offer=True),
                        Tell(to="admin", what="expiring", profile=1, minutes=left, threshold=1440)]
    assert stand.row("client_subscription", 1)["notified_thresholds"] == "1440,10080,20160,43200"
    assert stand.sub.expiry_tick().tell == []


def test_a_month_never_hears_of_thirty_days_and_a_used_grace_is_not_offered(stand):
    stand.profile(1, "a", kind="month", days=29.5, start_days_ago=1.5)
    stand.profile(2, "b", kind="year", days=29.5, start_days_ago=300)
    stand.sql("INSERT INTO client_grace (client_id, grace_used) VALUES (2, 1)")
    got = stand.sub.expiry_tick()
    assert [t.profile for t in got.tell] == [2, 2] and not got.tell[0].grace_offer
    assert stand.row("client_subscription", 1)["notified_thresholds"] == ""


def test_expiring_uses_the_panel_rule_closest_first(stand):
    stand.profile(1, "a", kind="year", days=20, start_days_ago=345)     # год: порог 30 дней
    stand.profile(2, "b", kind="month", days=10, start_days_ago=20)     # месяц: порог 7 дней — мимо
    stand.profile(3, "c", kind="week", days=3, start_days_ago=4)        # короче 12 дней — всегда
    stand.profile(4, "d", days=-1)
    assert [(e.profile, e.left_s) for e in stand.sub.expiring()] == [(3, 3 * DAY), (1, 20 * DAY)]
