"""Снятые шлюзы — отдельным счётом профиля: устройство, которое в этом месяце стояло в слоте шлюза, снято — его месяц не
среди снятых устройств, не в итоге профиля и не против предела, но в итоге сервера и в архиве месяца.

Цена ошибки: расход прежнего шлюза, сотни гигабайт чужого трафика, приписан устройствам администратора; снятый шлюз
пропадает из итога сервера; отметка прошлого месяца уводит обычный расход мимо предела; пользователь, получивший бывший
шлюз, обходит предел профиля его снятием.
"""
from __future__ import annotations

import pytest

from ._make import GB
from .test_pair import _pair, _used
from .test_removed import NO_BONUS, _boom, _remove


def _split(w, p) -> tuple[int, int, int]:
    """(расход месяца профиля, из него снятые устройства, мимо него снятые шлюзы)."""
    u = w.traffic.month(p)
    return tuple(int(f.rx) + int(f.tx) for f in (u.month, u.removed, u.removed_gateways))


def _in_slot(w, p, name: str, spent: int):
    d = w.dev(p, name, as_=1)
    w.devices.gateway_put(d, True)
    w.use(d, spent)
    return d


def _archived(w) -> list[tuple[object, ...]]:
    return [tuple(r) for r in w.kernel.conn().execute(
        "SELECT device_id, client_id, rx FROM traffic_monthly ORDER BY rx").fetchall()]


# ── счёт ─────────────────────────────────────────────────────────────────────

def test_a_replaced_gateway_removed_later_is_a_removed_gateway(w):
    p = w.admin()
    old = _in_slot(w, p, "Old", 700)
    new = w.dev(p, "New", as_=1)
    w.devices.gateway_put(old, False)
    w.devices.gateway_put(new, True)
    w.use(old, 30)                                        # и после выхода из слота
    w.use(new, 5)
    total = w.traffic.month_total()
    _remove(w, old, 1)
    assert _split(w, p) == (0, 0, 730)
    assert w.traffic.month_total() == total, "снятие прежнего шлюза изменило итог сервера"
    assert [int(m.month.rx) for m in w.traffic.months() if m.profile == p] == [0], "снятый шлюз посчитан не как живой"


def test_a_gateway_removed_with_its_slot_is_a_removed_gateway(w):
    p = w.admin()
    d = _in_slot(w, p, "Gw", 70)
    w.devices.gateway_put(d, False)
    _remove(w, d, 1)
    assert _split(w, p) == (0, 0, 70)


def test_a_device_put_into_the_slot_brings_its_whole_month(w):
    p = w.admin()
    d = w.dev(p, as_=1)
    w.use(d, 40)
    w.devices.gateway_put(d, True)
    w.use(d, 2)
    w.devices.gateway_put(d, False)
    _remove(w, d, 1)
    assert _split(w, p) == (0, 0, 42)


def test_ordinary_devices_and_gateways_are_counted_apart(w):
    p = w.admin()
    gw, d = _in_slot(w, p, "Gw", 100), w.dev(p, "Phone", as_=1)
    w.use(d, 9)
    w.devices.gateway_put(gw, False)
    _remove(w, d, 1)
    _remove(w, gw, 1)
    assert _split(w, p) == (9, 9, 100)


def test_the_share_through_the_gateways_after_the_slot_stays_in_the_server_total(w):
    p = w.admin()
    d = _in_slot(w, p, "Gw", 100)
    w.devices.gateway_put(d, False)
    with w.kernel.tx(counters=True):
        w.kernel.conn().execute("UPDATE device_traffic SET rf_rx_month = 40, rf_tx_month = 2 WHERE device_id = ?", (int(d),))
    _remove(w, d, 1)
    got = w.traffic.month_total().rf_devices
    assert (got.rx, got.tx) == (40, 2)
    assert int(w.traffic.month(p).rf_month.rx) == 0


def test_a_gateway_without_usage_leaves_no_row(w):
    p = w.admin()
    d = w.dev(p, as_=1)
    w.devices.gateway_put(d, True)
    w.devices.gateway_put(d, False)
    _remove(w, d, 1)
    assert w.kernel.conn().execute("SELECT COUNT(*) FROM client_traffic").fetchone()[0] == 0


def test_a_removal_that_rolled_back_leaves_the_gateway_its_usage(w):
    p = w.admin()
    d = _in_slot(w, p, "Gw", 500)
    w.devices.gateway_put(d, False)
    w.extra_lifecycle[-1].reset("device_leaving").answer_with("device_leaving", _boom)
    with pytest.raises(RuntimeError):
        _remove(w, d, 1)
    assert w.month(d) == (500, 0) and _split(w, p) == (500, 0, 0)


# ── окно переезда ────────────────────────────────────────────────────────────

def test_the_mark_goes_to_the_remaining_record_of_the_pair(w):
    """Двойник рождён после выхода из слота: отметка есть только у первой записи, финал снимает именно её."""
    w.wires.window()
    p = w.admin()
    d = _in_slot(w, p, "Gw", 300)
    w.devices.gateway_put(d, False)
    twin = w.devices.twin_add(d, "awg1")
    w.devices.twin_keep(d)
    assert w.month(twin) == (300, 0)
    _remove(w, twin, 1)
    assert _split(w, p) == (0, 0, 300)


def test_both_records_of_the_pair_leave_the_slot_and_are_counted_once(w):
    p, first, twin = _pair(w)
    _used(w, first, twin, 100, 50)
    w.devices.gateway_put(first, True)
    w.devices.forget(twin)
    w.devices.forget(first)
    assert _split(w, p) == (0, 0, 150)


# ── месяц ────────────────────────────────────────────────────────────────────

def test_the_month_change_between_the_slot_and_the_removal_makes_it_ordinary(w):
    w.tick("traffic.month")
    p = w.admin()
    d = _in_slot(w, p, "Gw", 80)
    w.devices.gateway_put(d, False)
    w.new_month()
    w.use(d, 6)
    _remove(w, d, 1)
    assert _split(w, p) == (6, 6, 0), "отметка прошлого месяца осталась"


def test_the_mark_goes_with_the_month_even_without_usage(w):
    w.tick("traffic.month")
    p = w.admin()
    d = w.dev(p, as_=1)
    w.devices.gateway_put(d, True)
    w.devices.gateway_put(d, False)
    w.new_month()
    w.use(d, 6)
    _remove(w, d, 1)
    assert _split(w, p) == (6, 6, 0)


def test_a_gateway_standing_over_the_month_change_is_still_a_gateway(w):
    w.tick("traffic.month")
    p = w.admin()
    d = _in_slot(w, p, "Gw", 80)
    w.new_month()
    w.use(d, 6)
    w.devices.gateway_put(d, False)
    _remove(w, d, 1)
    assert _split(w, p) == (0, 0, 6)


def test_the_reset_archives_removed_gateways_as_a_row_of_their_own_and_zeroes_them(w):
    w.tick("traffic.month")
    p = w.admin()
    gw, d = _in_slot(w, p, "Gw", 100), w.dev(p, "Phone", as_=1)
    w.use(d, 9)
    w.devices.gateway_put(gw, False)
    _remove(w, d, 1)
    _remove(w, gw, 1)
    w.new_month()
    assert _archived(w) == [(None, int(p), 9), (None, int(p), 100)]
    assert _split(w, p) == (0, 0, 0)
    assert int(w.traffic.month_total().month.rx) == 0


# ── предел профиля ───────────────────────────────────────────────────────────

def _limited(w, limit: int):
    w.admin()
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, limit, notify=False)
    return p


def test_a_removed_gateway_takes_no_part_in_the_profile_limit(make):
    w = make(settings=NO_BONUS)
    p = _limited(w, GB)
    gw, d = w.dev(p, "Gw"), w.dev(p, "Phone")
    w.devices.gateway_put(gw, True)
    w.use(gw, 5 * GB)
    w.devices.forget(gw)
    w.use(d, 1)
    assert _split(w, p) == (1, 0, 5 * GB)
    assert w.profile_reasons(p) == [], "снятый шлюз засчитан против предела профиля"


def test_a_former_gateway_given_to_a_user_does_not_bypass_the_limit_by_its_removal(make):
    w = make(settings=NO_BONUS)
    p = _limited(w, GB)
    d = w.dev(w.users.admin().id, "Gw", as_=1)
    w.devices.gateway_put(d, True)
    w.devices.gateway_put(d, False)
    with w.as_(1):
        w.devices.move(d, p)
    w.use(d, GB - 100)
    _remove(w, d)
    assert _split(w, p) == (GB - 100, GB - 100, 0)
    w.use(w.dev(p, "New"), 100)
    assert w.profile_reasons(p) == ["traffic_profile"], "снятие бывшего шлюза обошло предел профиля"
