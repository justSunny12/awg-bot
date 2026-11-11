"""Пределы, добавка, месячный сброс и чтения модуля трафика агента с подставными
портами.

Цена ошибки: предел пары переезда по одной записи — человеку двойной предел;
закрытый профиль администратора — администратор без VPN; добавка второй раз за
месяц — предел не действует; второй сброс того же месяца — второй раз обнуляет
счётчики и рассылает «трафик обнулён»; запись предела устройства, снявшая
причину профиля, — открывает закрытое пределом профиля.
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic.model import ADMIN_PROFILE, BONUS, NO_DEVICE, NO_PROFILE, Bonus
from awgbot.proto.errors import ApiError
from tests.trafficstand import GB, Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "bot.db")
    yield s
    s.close()


def _tells(report):
    return [(t.to, t.what, t.profile, t.device) for t in report.tell]


def _why(exc):
    return exc.value.data["why"]


# ── такт пределов ────────────────────────────────────────────────────────────

def test_a_pair_of_twins_is_judged_by_its_sum_against_one_limit(st):
    p = st.profile()
    old = st.device(p, limit=10 * GB)
    twin = st.device(p, limit=10 * GB, twin_of=old)
    st.use(old, 5 * GB)
    st.use(twin, 5 * GB)
    report = st.traffic.limits_tick()
    assert ("owner", "device_over", p, twin) in _tells(report)
    assert (twin, "traffic_device") in st.blocks.device
    assert not [t for t in report.tell if t.device == old], "старая запись пары судится у двойника"


def test_the_device_limit_closes_once_and_says_once(st):
    p = st.profile()
    d = st.device(p, limit=GB)
    st.use(d, GB)
    assert _tells(st.traffic.limits_tick()) == [("owner", "device_over", p, d)]
    assert _tells(st.traffic.limits_tick()) == []
    assert "dev_over:%d" % d in st.quota(p)["traffic_notified"]


def test_the_holder_is_told_after_the_owner(st):
    p, h = st.profile("p"), st.profile("h")
    d = st.device(p, limit=GB, holder=h)
    st.use(d, GB)
    assert [(t.to, t.what) for t in st.traffic.limits_tick().tell] == [("owner", "device_over"),
                                                                       ("holder", "device_over")]


def test_the_warning_comes_once_at_the_threshold(st):
    st.conf = type(st.conf)(**{**st.conf.__dict__, "warn_percent": 50})
    p = st.profile(limit=10 * GB)
    d = st.device(p, limit=10 * GB)
    st.use(d, 5 * GB)
    tells = st.traffic.limits_tick().tell
    assert [(t.what, t.percent) for t in tells] == [("device_warn", 50), ("profile_warn", 50)]
    assert st.traffic.limits_tick().tell == []
    assert st.blocks.calls == []


def test_the_admin_profile_is_not_closed_only_told(st):
    p = st.profile(limit=GB, admin=True)
    d = st.device(p, limit=GB)
    st.use(d, 2 * GB)
    assert _tells(st.traffic.limits_tick()) == [("admin", "admin_device_over", p, d),
                                                ("admin", "admin_profile_over", p, None)]
    assert st.blocks.calls == []


def test_gateway_slots_take_no_part_in_the_limits(st):
    p = st.profile(limit=GB)
    gw = st.device(p, limit=GB, gateway=True)
    st.use(gw, 5 * GB)
    assert st.traffic.limits_tick().tell == []
    assert st.blocks.calls == []


def test_an_inactive_profile_is_not_judged(st):
    p = st.profile(limit=GB, active=False)
    st.use(st.device(p), 5 * GB)
    assert st.traffic.limits_tick().tell == []


def test_the_bonus_is_given_once_a_month_then_the_profile_closes(st):
    st.conf = type(st.conf)(**{**st.conf.__dict__, "bonus": 5})
    p = st.profile(limit=10 * GB)
    d = st.device(p)
    st.use(d, 10 * GB)
    tells = st.traffic.limits_tick().tell
    assert [(t.to, t.what, t.amount) for t in tells] == [("owner", "bonus", 5 * GB), ("admin", "bonus", 5 * GB)]
    assert tells[1].limit == 10 * GB
    q = st.quota(p)
    assert (q["bonus_bytes"], q["bonus_granted_month"]) == (5 * GB, 1)
    assert st.rows("SELECT close_reason FROM client_quota_histories WHERE client_id = ?", (p,)) == [("bonus_granted",)]
    assert st.traffic.limits_tick().tell == [], "в пределах добавки и после неё «80%» не приходит сразу"
    st.use(d, 15 * GB)
    tells = st.traffic.limits_tick().tell
    assert [(t.to, t.what) for t in tells] == [("owner", "profile_over"), ("admin", "profile_over")]
    assert (p, "traffic_profile") in st.blocks.profile and (d, "traffic_profile") in st.blocks.device
    assert st.quota(p)["bonus_bytes"] == 5 * GB, "добавка второй раз не выдана"


def test_with_the_bonus_off_the_profile_closes_at_once_and_the_admin_may_be_silent(st):
    st.conf = type(st.conf)(**{**st.conf.__dict__, "tell_over": False})
    p, h = st.profile("p", limit=GB), st.profile("h")
    d = st.device(p, holder=h)
    st.use(d, GB)
    assert _tells(st.traffic.limits_tick()) == [("holder", "profile_limit_off", p, d),
                                                ("owner", "profile_limit_off", p, None)]


def test_a_bonus_turned_on_later_does_not_open_a_closed_profile(st):
    p = st.profile(limit=GB)
    st.use(st.device(p), GB)
    st.traffic.limits_tick()
    st.conf = type(st.conf)(**{**st.conf.__dict__, "bonus": 5})
    assert st.traffic.limits_tick().tell == []
    assert st.quota(p)["bonus_bytes"] == 0


def test_after_a_refused_write_lock_the_tick_commits_as_before(st):
    import sqlite3

    from awgbot.agent.kernel.db import Kernel
    kernel = Kernel(st.db.path, busy_timeout_ms=50)
    traffic = st.module(kernel)
    p = st.profile()
    d = st.device(p, limit=GB)
    st.use(d, GB)
    raw = sqlite3.connect(st.db.path)
    try:
        raw.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError):
            traffic.limits_tick()
        raw.rollback()
        assert _tells(traffic.limits_tick()) == [("owner", "device_over", p, d)]
        assert f"dev_over:{d}" in st.quota(p)["traffic_notified"], "запись после отказа замка закоммичена"
    finally:
        raw.close()
        kernel.close()


# ── пределы администратором ──────────────────────────────────────────────────

def test_the_device_limit_goes_on_both_rows_and_a_higher_one_opens(st):
    p = st.profile()
    old = st.device(p, limit=GB)
    twin = st.device(p, limit=GB, twin_of=old)
    st.use(old, GB)
    st.traffic.limits_tick()
    assert (twin, "traffic_device") in st.blocks.device
    st.blocks.device.add((twin, "traffic_profile"))
    got = st.traffic.limit_device_put(twin, 5 * GB)
    assert got.opened is True and got.limit == 5 * GB
    assert (st.row(old)["traffic_limit"], st.row(twin)["traffic_limit"]) == (5 * GB, 5 * GB)
    assert (twin, "traffic_profile") in st.blocks.device, "причина профиля на устройстве не тронута"
    assert "dev_over" not in st.quota(p)["traffic_notified"], "отметка снята: исчерпает снова — скажут снова"
    assert st.rows("SELECT traffic_limit, close_reason FROM device_quota_histories WHERE device_id = ?", (twin,)) \
        == [(GB, "limit_changed")]


def test_a_device_limit_still_below_the_use_keeps_the_reason(st):
    p = st.profile()
    d = st.device(p, limit=GB)
    st.use(d, 3 * GB)
    st.traffic.limits_tick()
    assert st.traffic.limit_device_put(d, 2 * GB).opened is False
    assert (d, "traffic_device") in st.blocks.device
    assert st.traffic.limit_device_put(d, 0).opened is True, "предел снят — причина снята"


def test_the_same_device_limit_leaves_no_history(st):
    p = st.profile()
    d = st.device(p, limit=GB)
    st.traffic.limit_device_put(d, GB)
    assert st.rows("SELECT * FROM device_quota_histories") == []


def test_the_profile_limit_opens_the_profile_and_its_devices_not_the_device_reason(st):
    p = st.profile(limit=GB)
    d = st.device(p, limit=GB)
    st.use(d, GB)
    st.traffic.limits_tick()
    assert (d, "traffic_device") in st.blocks.device
    st.blocks.profile.add((p, "traffic_profile"))
    st.blocks.device.add((d, "traffic_profile"))
    assert st.traffic.limit_profile_put(p, 10 * GB).opened is True
    assert (p, "traffic_profile") not in st.blocks.profile and (d, "traffic_profile") not in st.blocks.device
    assert (d, "traffic_device") in st.blocks.device
    assert st.quota(p)["traffic_limit"] == 10 * GB


def test_refusals_name_their_reason(st):
    admin = st.profile("a", admin=True)
    with pytest.raises(ApiError) as e:
        st.traffic.limit_profile_put(admin, GB)
    assert _why(e) == ADMIN_PROFILE
    assert st.quota(admin)["traffic_limit"] == 0
    with pytest.raises(ApiError) as e:
        st.traffic.limit_profile_put(999, GB)
    assert _why(e) == NO_PROFILE
    with pytest.raises(ApiError) as e:
        st.traffic.limit_device_put(999, GB)
    assert _why(e) == NO_DEVICE
    with pytest.raises(ApiError) as e:
        st.traffic.month(999)
    assert _why(e) == NO_PROFILE
    with pytest.raises(ApiError) as e:
        st.traffic.of_device(999)
    assert _why(e) == NO_DEVICE
    with pytest.raises(ApiError) as e:
        st.traffic.bonus_parse("10%% 50")
    assert _why(e) == BONUS


# ── добавка ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, want", [("0", Bonus("off")), ("50", Bonus("gb", gb=50)),
                                        ("10%", Bonus("pct", pct=10)), ("10% 50", Bonus("pct_cap", pct=10, cap=50))])
def test_the_bonus_text_is_parsed(st, text, want):
    assert st.traffic.bonus_parse(text) == want


def test_a_spoiled_bonus_setting_reads_as_the_default(st):
    st.conf = type(st.conf)(**{**st.conf.__dict__, "bonus": "много"})
    assert st.traffic.bonus() == Bonus("gb", gb=100)
    st.conf = type(st.conf)(**{**st.conf.__dict__, "bonus": 50.0})
    assert st.traffic.bonus() == Bonus("gb", gb=50)


# ── период и чтения ──────────────────────────────────────────────────────────

def test_the_period_reset_zeroes_the_period_and_keeps_the_month(st):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 0, 0)
    st.traffic.poll()
    st.peer(d, 700, 300)
    st.traffic.poll()
    st.traffic.period_reset(p)
    row = st.row(d)
    assert (row["traffic_rx_period"], row["traffic_tx_period"], row["traffic_rx_month"]) == (0, 0, 700)
    assert st.journal.ops == [("period", {"client_id": p})]


def test_the_profile_reads_sum_its_rows_without_the_gateway_slots(st):
    p = st.profile(limit=GB)
    old = st.device(p)
    twin = st.device(p, twin_of=old)
    gw = st.device(p, gateway=True)
    st.use(old, 100, 10)
    st.use(twin, 200, 20)
    st.use(gw, 5000, 5000)
    usage = st.traffic.month(p)
    assert (usage.month.rx, usage.month.tx, usage.limit) == (300, 30, GB)
    one = st.traffic.of_device(old)
    assert (one.month.rx, one.month.tx) == (300, 30), "устройство в окне переезда — суммой пары"
    assert [u.device for u in st.traffic.of_devices(p)] == [twin, gw]


# ── месячный сброс ───────────────────────────────────────────────────────────

def test_the_month_is_reset_once_and_force_resets_anyway(st):
    p = st.profile(limit=GB)
    st.use(st.device(p), 5)
    assert st.traffic.month_reset("2026-11") is not None
    assert st.state("last_monthly_reset") == "2026-11"
    assert st.traffic.month_reset("2026-11") is None
    assert st.traffic.month_reset("2026-10") is None
    assert st.journal.ops == [("month", {"month": "2026-11"})]
    assert st.traffic.month_reset("2026-11", force=True) is not None


def test_the_reset_archives_the_closed_month_and_clears_everything_of_the_month(st):
    st.conf = type(st.conf)(**{**st.conf.__dict__, "bonus": 5})
    p = st.profile(limit=GB)
    d = st.device(p, limit=GB)
    st.use(d, 2 * GB)
    st.traffic.limits_tick()
    st.db.set_state("rf_month_rx", "70")
    st.blocks.profile.add((p, "traffic_profile"))
    st.blocks.device |= {(d, "traffic_profile"), (d, "expiry")}
    report = st.traffic.month_reset("2026-11")
    assert report.month == "2026-10"
    assert st.rows("SELECT device_id, client_id, month, rx FROM traffic_monthly") == [(d, p, "2026-10", 2 * GB)]
    assert st.rows("SELECT month, rf_rx, rf_tx FROM server_traffic_monthly") == [("2026-10", 70, 0)]
    q = st.quota(p)
    assert (q["bonus_bytes"], q["bonus_granted_month"], q["traffic_notified"]) == (0, 0, "")
    assert st.row(d)["traffic_rx_month"] == 0 and st.state("rf_month_rx") == "0"
    assert st.blocks.device == {(d, "expiry")} and st.blocks.profile == set()


def test_the_reset_tells_the_owner_and_each_holder_once(st):
    a, b, h = st.profile("a", limit=GB), st.profile("b"), st.profile("h")
    own = st.device(a, limit=GB)
    st.device(a)                                         # без предела — не называется
    lent_a = st.device(a, limit=GB, holder=h)
    lent_b = st.device(b, limit=2 * GB, holder=h)
    st.device(b)
    tells = st.traffic.month_reset("2026-11").tell
    assert [(t.to, t.profile, t.limit, t.devices) for t in tells] == [
        ("owner", a, GB, (own,)), ("holder", h, None, (lent_a, lent_b))]
    assert all(t.what == "month_reset" for t in tells)
