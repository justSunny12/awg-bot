"""Модуль подписок агента: срок, первый период, продление, правка дат, сдвиг на N
дней, отсрочка, счёт приостановки — на стенде с подставными соседями.

Цена ошибки: продление, оставившее причину `paused` или `expiry`, — доступ закрыт
навсегда и снять нечем; долг отсрочки, не вычтенный из нового периода, — лишние
две недели; календарный месяц в поясе хранения вместо пояса показа — конец на
сутки раньше у продлений около полуночи; дни отсрочки из вызова — пользователь по
API назначил бы себе любые.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.subscription.model import KIND, NO_OFFER, NO_PROFILE, Tell
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil
from tests.substand import DAY, Stand

pytestmark = pytest.mark.unit


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


# ── чтение ───────────────────────────────────────────────────────────────────

def test_get_reads_the_period_and_fails_on_an_unknown_profile(stand):
    stand.profile(1, "Вера", kind="year", days=100, balance=5)
    sub = stand.sub.get(1)
    assert (sub.kind, sub.status, sub.pause, sub.pause_balance, sub.grace_used) == ("year", "active", None, 5, False)
    assert sub.end == stand.moment(stand.at + timedelta(days=100))
    with pytest.raises(ApiError) as e:
        stand.sub.get(99)
    assert _why(e) == ("failed", NO_PROFILE)


def test_remaining_is_zero_without_a_term_and_after_the_end(stand):
    stand.profile(1, "a", days=2)
    stand.profile(2, "b", kind="never", days=None)
    stand.profile(3, "c", days=-1)
    assert stand.sub.remaining(1) == 2 * DAY
    assert stand.sub.remaining(2) == 0 and stand.sub.remaining(3) == 0 and stand.sub.remaining(99) == 0


# ── первый период ────────────────────────────────────────────────────────────

def test_start_opens_the_first_period_from_now_with_the_first_credit(stand):
    stand.sql("INSERT INTO clients (id) VALUES (7)")
    got = stand.sub.start(7, "year")
    row = stand.row("client_subscription", 7)
    assert row["period_start"] == stand.moment() and row["period_kind"] == "year" and row["status"] == "active"
    assert got.end == row["period_end"] == stand.moment(timeutil.add_period(stand.at, "year"))
    assert (got.credit.after, got.credit.reason, got.tell) == (28, "credited", [])
    assert stand.row("client_pause", 7)["pause_balance_days"] == 28


def test_start_without_a_term_and_with_an_unknown_kind(stand):
    stand.sql("INSERT INTO clients (id) VALUES (7)")
    got = stand.sub.start(7, "never")
    assert got.end is None and stand.row("client_pause", 7) is None
    stand.conf = replace(stand.conf, kinds=("month",))
    with pytest.raises(ApiError) as e:
        stand.sub.start(7, "year")
    assert _why(e) == ("failed", KIND)


# ── продление ────────────────────────────────────────────────────────────────

def test_extend_refuses_an_unknown_kind_before_looking_at_the_profile(stand):
    stand.conf = replace(stand.conf, kinds=("month",))
    with pytest.raises(ApiError) as e:
        stand.sub.extend(99, "year", False)
    assert _why(e) == ("failed", KIND)
    with pytest.raises(ApiError) as e:
        stand.sub.extend(99, "month", False)
    assert _why(e) == ("failed", NO_PROFILE)


def test_extend_keeps_the_remainder_and_takes_off_the_grace_debt(stand):
    stand.profile(1, "a", kind="year", days=10)
    stand.sql("INSERT INTO client_grace (client_id, grace_used, grace_pending_cut) VALUES (1, 1, ?)", (3 * DAY,))
    got = stand.sub.extend(1, "month", True)
    want = timeutil.add_period(stand.at, "month", extra_seconds=10 * DAY - 3 * DAY)
    assert got.end == stand.moment(want)
    assert stand.row("client_grace", 1) is None and stand.count("client_grace_histories", 1) == 1
    assert got.credit.reason == "grace"                      # в закрываемом периоде брали отсрочку


def test_extend_starts_a_new_period_resets_thresholds_and_period_traffic(stand):
    stand.profile(1, "a", kind="month", days=5, balance=3)
    stand.sql("UPDATE client_subscription SET notified_thresholds = '1440,10080' WHERE client_id = 1")
    got = stand.sub.extend(1, "year", False)
    row = stand.row("client_subscription", 1)
    assert row["period_start"] == stand.moment() and row["period_kind"] == "year" and row["notified_thresholds"] == ""
    assert ("period_reset", 1, "", True, False) in stand.calls
    assert stand.count("client_subscription_histories", 1) == 1
    assert got.credit.after == 31 and stand.row("client_pause", 1)["pause_balance_days"] == 31
    assert got.tell == [Tell(to="owner", what="extended", profile=1, end=got.end, credit=got.credit)]


def test_a_subscription_without_a_term_has_no_end_and_nothing_to_pause(stand):
    # бессрочной подписку делает правка дат (продление «в бессрочную» — отказ, см. правило
    # продления): конца нет, брать приостановку не с чего, вид «без срока» счёт не пополняет
    stand.profile(1, "a", kind="year", days=5, balance=40)
    got = stand.sub.dates_put(1, stand.moment(), None)
    assert got.end is None and stand.end(1) is None
    assert stand.sub.pause_available(1) == 0
    credit = stand.sub.credit_for(1, "never")
    assert (credit.after, credit.reason) == (0, "none")


def test_extend_of_an_expired_profile_takes_off_only_expiry(stand):
    stand.profile(1, "a", days=-3, status="expired", devices=(10, 11, 12), held={10: 70, 11: 71})
    stand.profile_reasons[1] = {"expiry"}
    stand.device_reasons.update({10: {"expiry"}, 11: {"expiry", "traffic_device"}, 12: {"expiry"}})
    got = stand.sub.extend(1, "month", False)
    assert stand.profile_reasons[1] == set() and stand.device_reasons[11] == {"traffic_device"}
    assert stand.row("client_subscription", 1)["status"] == "active"
    assert got.credit.reason == "expired"                    # месяц после истечения не начисляется
    # доступ вернулся только там, где он вернулся: 11 закрыт трафиком, у 12 держателя нет
    assert [t for t in got.tell if t.to == "holder"] == [Tell(to="holder", what="access_back", profile=1, device=10)]


@pytest.mark.parametrize("mode", ["user", "admin_fixed"])
def test_extend_closes_a_running_pause_with_a_term_first(stand, mode):
    stand.profile(1, "a", kind="year", days=20, balance=10, devices=(10,), held={10: 70})
    if mode == "user":
        stand.sub.pause(1, 4)
    else:
        stand.sub.pause_admin(1, 4 if mode == "admin_fixed" else 0)
        stand.profile_reasons[1] = {"paused"}
        stand.device_reasons[10] = {"paused"}
    stand.tick(2 * DAY)
    got = stand.sub.extend(1, "year", True)
    assert stand.profile_reasons.get(1, set()) == set() and stand.device_reasons[10] == set()
    assert stand.row("client_pause", 1)["pause_active_since"] is None
    assert stand.count("client_pause_histories", 1) >= 1
    assert Tell(to="holder", what="pause_ended", profile=1, device=10) in got.tell
    assert stand.sub.get(1).pause is None and got.end is not None


def test_extend_under_an_open_admin_pause_is_refused_and_the_pause_stays(stand):
    """Приостановку без срока ставит администратор и он же её снимает: продление её не закрывает."""
    stand.profile(1, "a", kind="year", days=20, balance=10, devices=(10,), held={10: 70})
    stand.sub.pause_admin(1, 0)
    stand.profile_reasons[1] = {"paused"}
    stand.device_reasons[10] = {"paused"}
    stand.tick(2 * DAY)
    with pytest.raises(ApiError) as e:
        stand.sub.extend(1, "year", True)
    assert _why(e) == ("failed", "open_pause")
    assert stand.profile_reasons[1] == {"paused"} and stand.device_reasons[10] == {"paused"}
    assert stand.sub.get(1).pause is not None


def test_extend_runs_the_month_in_the_display_zone(tmp_path):
    """01.03 01:00 UTC+5 — в поясе хранения ещё 28.02 23:00 UTC+3: месяц от него
    кончился бы 29.03, а в поясе показа он кончается 01.04 — как у прежнего
    помощника времени, потому что сдвиг идёт в поясе «сейчас»."""
    s = Stand(tmp_path / "k.db", tz=timezone(timedelta(hours=5)))
    try:
        s.at = datetime(2027, 3, 1, 1, 0, tzinfo=timezone(timedelta(hours=5)))
        s.profile(1, "a", days=1)
        got = s.sub.extend(1, "month", False)
        assert got.end == s.moment(timeutil.add_period(s.at, "month"))
        assert datetime.fromisoformat(got.end).astimezone(s.tz).date().isoformat() == "2027-04-01"
    finally:
        s.close()


# ── правка дат ───────────────────────────────────────────────────────────────

def test_dates_put_refuses_the_service_profile(stand):
    stand.profile(1, "svc", kind=None, service=True)
    with pytest.raises(ApiError) as e:
        stand.sub.dates_put(1, stand.moment(), None)
    assert _why(e) == ("failed", NO_PROFILE)


def test_dates_put_into_the_past_expires_with_the_blocks(stand):
    stand.profile(1, "a", days=10, devices=(10,), held={10: 70})
    got = stand.sub.dates_put(1, stand.moment(stand.at - timedelta(days=40)), stand.moment(stand.at - timedelta(days=1)))
    assert got.status == "expired" and stand.row("client_subscription", 1)["status"] == "expired"
    assert stand.profile_reasons[1] == {"expiry"} and stand.device_reasons[10] == {"expiry"}
    assert got.tell == [Tell(to="holder", what="access_stopped", profile=1, device=10),
                        Tell(to="owner", what="expired", profile=1)]


def test_dates_put_into_the_future_reactivates_an_expired_profile(stand):
    stand.profile(1, "a", days=-1, status="expired", devices=(10,), held={10: 70})
    stand.profile_reasons[1], stand.device_reasons[10] = {"expiry"}, {"expiry"}
    end = stand.moment(stand.at + timedelta(days=30))
    got = stand.sub.dates_put(1, stand.moment(), end)
    assert got.status == "active" and stand.device_reasons[10] == set()
    assert got.tell == [Tell(to="holder", what="access_back", profile=1, device=10),
                        Tell(to="owner", what="extended", profile=1, end=end)]


def test_dates_put_on_an_open_admin_pause_edits_the_saved_end(stand):
    stand.profile(1, "a", days=10)
    stand.sub.pause_admin(1, 0)
    end = stand.moment(stand.at + timedelta(days=50))
    stand.sub.dates_put(1, stand.moment(), end)
    assert stand.end(1) is None and stand.row("client_pause", 1)["pause_saved_end"] == end


# ── +N дней перечню ──────────────────────────────────────────────────────────

def test_days_plan_orders_by_name_and_skips_the_service_and_the_unknown(stand):
    stand.profile(1, "Юля", days=10)
    stand.profile(2, "аня", days=-2, status="expired")
    stand.profile(3, "Борис", kind="never", days=None)
    stand.profile(4, "svc", kind=None, service=True)
    plan = stand.sub.days_plan([1, 2, 3, 4, 99], 7)
    assert [p.profile for p in plan] == [2, 3, 1]
    assert plan[0].from_now and plan[0].new_end == stand.moment(stand.at + timedelta(days=7))
    assert plan[1].unlimited and plan[1].new_end is None
    assert plan[2].new_end == stand.moment(stand.at + timedelta(days=17)) and not plan[2].from_now


def test_days_add_tells_holders_only_and_writes_in_one_transaction(stand):
    stand.profile(1, "a", days=-2, status="expired", devices=(10,), held={10: 70})
    stand.profile_reasons[1], stand.device_reasons[10] = {"expiry"}, {"expiry"}
    stand.profile(2, "b", days=5)
    stand.sub.pause_admin(2, 0)
    got = stand.sub.days_add([1, 2], 10)
    assert got.tell == [Tell(to="holder", what="access_back", profile=1, device=10)]
    assert stand.row("client_pause", 2)["pause_saved_end"] == stand.moment(stand.at + timedelta(days=15))
    assert stand.calls and all(c[4] for c in stand.calls if c[0] in ("profile_put", "device_put"))


# ── отсрочка ─────────────────────────────────────────────────────────────────

def test_grace_takes_its_days_from_the_settings_not_from_the_call(stand):
    stand.profile(1, "a", kind="year", days=5)
    stand.conf = replace(stand.conf, grace_days=9)
    end = stand.sub.grace_take(1)
    assert end == stand.moment(stand.at + timedelta(days=14))
    g = stand.row("client_grace", 1)
    assert (g["grace_used"], g["grace_pending_cut"]) == (1, 9 * DAY)


@pytest.mark.parametrize("kind, status, used", [("month", "active", 0), ("year", "expired", 0), ("year", "active", 1)])
def test_grace_is_refused_when_not_offered(stand, kind, status, used):
    stand.profile(1, "a", kind=kind, days=5, status=status)
    if used:
        stand.sql("INSERT INTO client_grace (client_id, grace_used) VALUES (1, 1)")
    before = stand.dump()
    with pytest.raises(ApiError) as e:
        stand.sub.grace_take(1)
    assert _why(e) == ("failed", NO_OFFER) and stand.dump() == before


def test_grace_days_stay_on_the_wall_clock_of_the_display_zone(tmp_path):
    """Отсрочка через переход на зимнее время: конец — в тот же час на циферблате,
    как и прежде (дни — в поясе показа, а не в постоянном поясе хранения)."""
    berlin = ZoneInfo("Europe/Berlin")
    s = Stand(tmp_path / "k.db", tz=berlin)
    try:
        s.at = datetime(2026, 10, 20, 12, 0, tzinfo=berlin)
        s.profile(1, "a", kind="year", days=3)
        end = datetime.fromisoformat(s.sub.grace_take(1)).astimezone(berlin)
        assert (end.month, end.day, end.hour) == (11, 6, 12)
    finally:
        s.close()


# ── счёт приостановки ────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, balance, status, grace, want", [
    ("year", 0, "active", 0, (0, 28, 56, "credited")),
    ("year", 50, "expired", 0, (50, 56, 56, "credited")),      # годовая — безусловно, до потолка
    ("year", 60, "active", 0, (60, 60, 56, "cap")),
    ("month", 4, "active", 0, (4, 6, 24, "credited")),
    ("month", 4, "expired", 0, (4, 4, 24, "expired")),
    ("month", 4, "active", 1, (4, 4, 24, "grace")),
    ("week", 4, "active", 0, (4, 4, 0, "none")),
    ("never", 4, "active", 0, (4, 0, 0, "none")),
])
def test_credit_for(stand, kind, balance, status, grace, want):
    stand.profile(1, "a", days=3, status=status, balance=balance)
    if grace:
        stand.sql("INSERT INTO client_grace (client_id, grace_used) VALUES (1, 1)")
    c = stand.sub.credit_for(1, kind)
    assert (c.before, c.after, c.cap, c.reason) == want and c.kind == kind


def test_credit_for_a_profile_yet_to_be_and_for_an_unknown_one(stand):
    assert stand.sub.credit_for(None, "month").after == 2
    with pytest.raises(ApiError) as e:
        stand.sub.credit_for(99, "month")
    assert _why(e) == ("failed", NO_PROFILE)
