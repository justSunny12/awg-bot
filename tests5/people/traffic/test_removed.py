"""Расход снятых устройств остаётся профилю: в месяце, в периоде, против предела, в архиве месяца — один раз.

Цена ошибки: предел профиля обходится снятием устройства и заведением нового; расход снятого в окне переезда
считается дважды или пропадает; снятие, которое откатилось, оставляет профилю чужой расход; счёт прошлого месяца
переходит в новый.
"""
from __future__ import annotations

import pytest

from ._make import GB
from .test_pair import _pair, _used

NO_BONUS = {"limits.traffic_bonus_gb": 0}


def _remove(w, d, tg: int = 700) -> None:
    with w.as_(tg):
        w.devices.remove(d)


def _month(w, p) -> tuple[int, int]:
    """(расход месяца профиля, из него — снятые устройства)."""
    u = w.traffic.month(p)
    return u.month.rx + u.month.tx, u.removed.rx + u.removed.tx


def _rows(w) -> int:
    return int(w.kernel.conn().execute("SELECT COUNT(*) FROM client_traffic").fetchone()[0])


def _limited(w, limit: int):
    w.admin()
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, limit, notify=False)
    return p


# ── счёт ─────────────────────────────────────────────────────────────────────

def test_the_usage_of_removed_devices_adds_up_and_the_server_total_stays(w):
    p = w.user(700)
    a, b, c = w.dev(p, "A"), w.dev(p, "B"), w.dev(p, "C")
    for d, n in ((a, 100), (b, 20), (c, 3)):
        w.use(d, n)
    total = w.traffic.month_total()
    _remove(w, a)
    _remove(w, b)
    assert _month(w, p) == (123, 120)
    assert w.traffic.month(p).period.rx == 123
    assert [m.month.rx for m in w.traffic.months() if m.profile == p] == [123]
    assert w.traffic.month_total() == total, "снятие устройства изменило итог сервера"


def test_the_share_through_the_gateways_stays_too(w):
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 100)
    with w.kernel.tx(counters=True):
        w.kernel.conn().execute("UPDATE device_traffic SET rf_rx_month = 40, rf_tx_month = 2 WHERE device_id = ?", (int(d),))
    _remove(w, d)
    rf = w.traffic.month(p).rf_month
    assert (rf.rx, rf.tx) == (40, 2)
    assert (w.traffic.month_total().rf_devices.rx, w.traffic.month_total().rf_devices.tx) == (40, 2)


def test_a_device_without_usage_leaves_no_row(w):
    p = w.user(700)
    _remove(w, w.dev(p))
    d = w.dev(p)
    assert w.devices.discard(d) is True
    assert _rows(w) == 0


def test_a_discarded_device_leaves_its_usage_as_any_other(w):
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 50)
    assert w.devices.discard(d) is True
    assert _month(w, p) == (50, 50)


def test_a_moved_device_leaves_nothing_to_the_donor(w):
    w.admin()
    a, b = w.user(700, "A"), w.user(701, "B")
    gone, d = w.dev(a, "Gone"), w.dev(a)
    w.use(gone, 5)
    w.use(d, 800)
    _remove(w, gone)
    with w.as_(1):
        w.devices.move(d, b)
    assert (_month(w, a), _month(w, b)) == ((5, 5), (800, 0))


def test_a_device_removed_by_its_holder_leaves_its_usage_to_the_owner(w):
    owner, other = w.user(700, "A"), w.user(701, "B")
    d = w.dev(owner)
    holder = w.hand(d, 700, 702)
    w.use(d, 60)
    _remove(w, d, 702)
    assert (_month(w, owner), _month(w, other)) == ((60, 60), (0, 0))
    assert holder is not None and _rows(w) == 1


def test_a_device_of_a_gateway_slot_leaves_its_usage_to_the_removed_gateways(w):
    """Устройство слота в счёте профиля не участвовало — и после ухода записи его там нет: его месяц — у снятых шлюзов."""
    p = w.admin()
    d = w.dev(p, as_=1)
    w.use(d, 70)
    w.devices.gateway_put(d, True)
    w.devices.forget(d)
    assert _month(w, p) == (0, 0) and w.traffic.month(p).removed_gateways.rx == 70


def test_a_leaving_profile_takes_its_row(w):
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 10)
    _remove(w, d)
    assert _rows(w) == 1
    assert w.users.remove(p) is True
    assert _rows(w) == 0


def test_a_removal_that_rolled_back_leaves_the_usage_where_it_was(w):
    """Сосед после traffic отказал в той же транзакции — расход остаётся у устройства, и только у него."""
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 500)
    last = w.extra_lifecycle[-1]
    last.reset("device_leaving").answer_with("device_leaving", _boom)
    with pytest.raises(RuntimeError):
        _remove(w, d)
    assert w.month(d) == (500, 0) and _month(w, p) == (500, 0) and _rows(w) == 0


def _boom(*_a, **_kw):
    raise RuntimeError("DUMMY")


# ── предел профиля ───────────────────────────────────────────────────────────

def test_the_profile_limit_is_not_bypassed_by_a_new_device(make):
    w = make(settings=NO_BONUS)
    p = _limited(w, GB)
    d = w.dev(p)
    w.use(d, GB - 100)
    _remove(w, d)
    n = w.dev(p, "New")
    w.use(n, 100)
    assert w.profile_reasons(p) == ["traffic_profile"] and w.reasons(n) == ["traffic_profile"], \
        "снятие устройства обошло предел профиля"


def test_a_closed_profile_stays_closed_after_the_removal_and_opens_by_a_limit_above_the_whole_usage(make):
    w = make(settings=NO_BONUS)
    p = _limited(w, GB)
    d = w.dev(p)
    w.use(d, 2 * GB)
    _remove(w, d)
    with w.as_(1):
        assert w.traffic.limit_profile_put(p, 2 * GB, notify=False).opened is False
    assert w.profile_reasons(p) == ["traffic_profile"], "предел сверен без снятого устройства"
    with w.as_(1):
        assert w.traffic.limit_profile_put(p, 3 * GB, notify=False).opened is True


def test_the_recheck_counts_the_removed_devices(make):
    w = make(settings=NO_BONUS)
    w.tick("traffic.month_catchup")
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 2 * GB)
    _remove(w, d)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.traffic.recheck([p])
    assert w.profile_reasons(p) == ["traffic_profile"]


# ── месяц и период ───────────────────────────────────────────────────────────

def test_the_reset_archives_the_removed_as_one_row_without_a_device_and_zeroes_it(w):
    w.tick("traffic.month")
    p = w.user(700)
    a, b, live = w.dev(p, "A"), w.dev(p, "B"), w.dev(p, "C")
    for d, n in ((a, 100), (b, 20), (live, 3)):
        w.use(d, n)
    _remove(w, a)
    _remove(w, b)
    w.new_month()
    rows = w.kernel.conn().execute("SELECT device_id, client_id, rx, tx FROM traffic_monthly ORDER BY rx").fetchall()
    assert [tuple(r) for r in rows] == [(int(live), int(p), 3, 0), (None, int(p), 120, 0)]
    assert _month(w, p) == (0, 0)
    assert w.traffic.month(p).period.rx == 123, "месячный сброс обнулил период"


def test_the_period_reset_zeroes_the_period_of_the_removed_and_keeps_the_month(w):
    p, other = w.user(700), w.user(701, "B")
    for q, tg in ((p, 700), (other, 701)):
        d = w.dev(q)
        w.use(d, 90)
        _remove(w, d, tg)
    w.traffic.period_reset(p)
    assert (w.traffic.month(p).period.rx, _month(w, p)) == (0, (90, 90))
    assert w.traffic.month(other).period.rx == 90, "обнулён период чужого профиля"


# ── окно переезда ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("by", ["first", "twin"])
def test_a_device_removed_in_the_window_is_counted_once(w, by):
    p, first, twin = _pair(w)
    _used(w, first, twin, 100, 50)
    w.devices.remove(first if by == "first" else twin)
    assert _month(w, p) == (150, 150)


def test_the_final_of_the_move_leaves_nothing_to_the_profile(w):
    p, first, twin = _pair(w)
    _used(w, first, twin, 100, 50)
    w.devices.twin_keep(first)
    assert _month(w, p) == (150, 0) and _rows(w) == 0


def test_a_forgotten_half_gives_its_usage_to_the_other_and_a_single_record_to_the_profile(w):
    p, first, twin = _pair(w)
    _used(w, first, twin, 100, 50)
    w.devices.forget(twin)
    assert _month(w, p) == (150, 0) and w.month(first) == (150, 0)
    w.devices.forget(first)
    assert _month(w, p) == (150, 150)
