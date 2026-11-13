"""Правило продления — у модуля подписок агента: какие виды периода продление даёт профилю.

- подписке без срока продление не даётся вовсе, вид «без срока» — никому, вид не длиннее
  долга отсрочки (в полных днях) — тоже; отказ — до любых изменений, и до выхода из
  приостановки тоже;
- перечень `extend_kinds` и отказы `extend` — одно правило: вид в перечне тогда и только
  тогда, когда продление им не отказывает по этому правилу;
- открытая приостановка администратора — не «без срока»: конец на её время пуст, настоящий
  сохранён.

Цена ошибки: вид короче долга — новый период кончается в прошлом, человек платит и остаётся
без доступа; отказ после выхода из приостановки — приостановка снята, а продления нет;
перечень, разошедшийся с отказами, — кнопка, которая всегда «устарела», либо срок, которого
на экране нет.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from awgbot.agent.subscription.model import DEBT, FOREVER, KIND, KIND_MIN_DAYS, NO_PROFILE, OPEN_PAUSE, UNLIMITED
from awgbot.proto.errors import ApiError
from tests.substand import CONF, DAY, Stand

pytestmark = pytest.mark.unit

RULE = (UNLIMITED, OPEN_PAUSE, FOREVER, DEBT)


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _debt(stand: Stand, pid: int, seconds: int) -> None:
    stand.sql("INSERT INTO client_grace (client_id, grace_used, grace_pending_cut) VALUES (?, 1, ?)", (pid, seconds))


def _snapshot(stand: Stand):
    """Всё, что продление могло бы тронуть: таблицы модуля, причины, обращения к соседям."""
    return (stand.dump(), {k: set(v) for k, v in stand.profile_reasons.items()},
            {k: set(v) for k, v in stand.device_reasons.items()}, list(stand.calls))


def _refused(stand: Stand, pid: int, kind: str, keep: bool = False) -> dict:
    with pytest.raises(ApiError) as e:
        stand.sub.extend(pid, kind, keep)
    assert e.value.name == "failed"
    return dict(e.value.data)


# ── три отказа: до любых изменений ───────────────────────────────────────────

def test_an_unlimited_subscription_is_not_extended_and_nothing_is_touched(stand):
    stand.profile(1, "a", kind="never", days=None, balance=7, devices=(10,), held={10: 70})
    before = _snapshot(stand)
    for kind in CONF.kinds:
        assert _refused(stand, 1, kind) == {"why": UNLIMITED}
    assert _snapshot(stand) == before
    assert stand.sub.extend_kinds(1) == []


def test_the_kind_without_a_term_is_refused_to_everyone_and_nothing_is_touched(stand):
    stand.profile(1, "a", kind="year", days=5, balance=40, devices=(10,), held={10: 70})
    stand.profile(2, "b", kind="month", days=-3, status="expired")
    before = _snapshot(stand)
    assert _refused(stand, 1, "never", True) == {"why": FOREVER}
    assert _refused(stand, 2, "never") == {"why": FOREVER}
    assert _snapshot(stand) == before
    assert stand.sub.extend_kinds(1) == stand.sub.extend_kinds(2) == ["day", "week", "month", "year"]


def test_a_kind_not_longer_than_the_grace_debt_is_refused_with_the_debt_in_days(stand):
    stand.profile(1, "a", kind="year", days=10, devices=(10,), held={10: 70})
    _debt(stand, 1, 14 * DAY)
    before = _snapshot(stand)
    assert _refused(stand, 1, "day") == {"why": DEBT, "days": 14}
    assert _refused(stand, 1, "week", True) == {"why": DEBT, "days": 14}
    assert _snapshot(stand) == before
    assert stand.sub.extend_kinds(1) == ["month", "year"]
    stand.sub.extend(1, "month", False)                      # длиннее долга — даётся
    assert stand.row("client_grace", 1) is None


def test_the_unknown_kind_and_the_missing_profile_are_named_before_the_rule(stand):
    stand.profile(1, "a", kind="never", days=None)
    stand.conf = replace(stand.conf, kinds=("month", "never"))
    assert _refused(stand, 1, "year") == {"why": KIND, "kind": "year"}
    assert _refused(stand, 99, "never") == {"why": NO_PROFILE}
    with pytest.raises(ApiError) as e:
        stand.sub.extend_kinds(99)
    assert (e.value.name, e.value.data) == ("failed", {"why": NO_PROFILE})


# ── граница долга ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("debt, kinds", [
    (0, ["day", "week", "month", "year"]),
    (DAY - 1, ["day", "week", "month", "year"]),             # неполный день долга — ещё не день
    (DAY, ["week", "month", "year"]),
    (7 * DAY - 3600, ["week", "month", "year"]),             # 6 дней 23 часа: неделя длиннее
    (7 * DAY, ["month", "year"]),                            # ровно неделя: неделю — нет
    (28 * DAY - 1, ["month", "year"]),
    (28 * DAY, ["year"]),                                    # ровно 28 дней: месяц — нет
    (365 * DAY, []),
])
def test_the_debt_boundary_counts_full_days_against_the_shortest_length_of_a_kind(stand, debt, kinds):
    stand.profile(1, "a", kind="year", days=10)
    if debt:
        _debt(stand, 1, debt)
    assert stand.sub.extend_kinds(1) == kinds
    for kind in ("day", "week", "month", "year"):
        if kind in kinds:
            continue
        assert _refused(stand, 1, kind) == {"why": DEBT, "days": debt // DAY}
    if kinds:
        got = stand.sub.extend(1, kinds[0], False)
        assert got.end is not None and stand.end(1) > stand.at          # новый период — не в прошлом


def test_the_list_keeps_the_order_of_the_settings_and_only_their_kinds(stand):
    stand.profile(1, "a", kind="month", days=3)
    stand.conf = replace(stand.conf, kinds=("year", "never", "day"))
    assert stand.sub.extend_kinds(1) == ["year", "day"]
    assert set(KIND_MIN_DAYS) == {"day", "week", "month", "year"}


# ── приостановка ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["user", "admin_fixed", "admin_open"])
@pytest.mark.parametrize("kind, why", [("never", FOREVER), ("week", DEBT)])
def test_a_refusal_does_not_take_the_profile_out_of_its_pause(stand, mode, kind, why):
    stand.profile(1, "a", kind="year", days=20, balance=10, devices=(10,), held={10: 70})
    _debt(stand, 1, 14 * DAY)
    if mode == "user":
        stand.sub.pause(1, 4)
    else:
        stand.sub.pause_admin(1, 4 if mode == "admin_fixed" else 0)
        stand.profile_reasons[1] = {"paused"}
    before = _snapshot(stand)
    # открытая приостановка администратора отказывает раньше прочего: её сначала снимают
    assert _refused(stand, 1, kind)["why"] == (OPEN_PAUSE if mode == "admin_open" else why)
    assert _snapshot(stand) == before
    assert stand.sub.get(1).pause is not None


def test_an_open_admin_pause_is_not_extended_and_says_its_own_reason(stand):
    # конец на время открытой приостановки пуст, настоящий сохранён: это не «без срока», но и
    # продления нет — приостановку, поставленную без срока, сначала снимает администратор
    stand.profile(1, "a", kind="month", days=20)
    stand.sub.pause_admin(1, 0)
    assert stand.sub.get(1).end is None
    assert stand.sub.extend_kinds(1) == []
    stand.tick(DAY)
    before = _snapshot(stand)
    assert _refused(stand, 1, "month") == {"why": OPEN_PAUSE}
    assert _snapshot(stand) == before and stand.sub.get(1).pause is not None


def test_an_open_admin_pause_of_an_unlimited_subscription_stays_unlimited(stand):
    stand.profile(1, "a", kind="never", days=None)
    stand.sub.pause_admin(1, 0)
    before = _snapshot(stand)
    assert stand.sub.extend_kinds(1) == []
    assert _refused(stand, 1, "month") == {"why": UNLIMITED}
    assert _snapshot(stand) == before


# ── перечень и отказы — одно правило ─────────────────────────────────────────

def _cases(stand: Stand) -> list[int]:
    """Профили всех состояний, от которых зависит правило."""
    stand.profile(1, "plain", kind="month", days=9)
    stand.profile(2, "unlimited", kind="never", days=None)
    stand.profile(3, "expired", kind="week", days=-2, status="expired")
    for pid, debt in ((4, DAY), (5, 7 * DAY), (6, 14 * DAY), (7, 28 * DAY), (8, 400 * DAY)):
        stand.profile(pid, f"debt{pid}", kind="year", days=30)
        _debt(stand, pid, debt)
    stand.profile(9, "open", kind="year", days=30)
    stand.sub.pause_admin(9, 0)
    stand.profile(10, "open-unlimited", kind="never", days=None)
    stand.sub.pause_admin(10, 0)
    stand.profile(11, "paused-debt", kind="year", days=30, balance=5)
    _debt(stand, 11, 7 * DAY)
    stand.sub.pause(11, 3)
    return list(range(1, 12))


@pytest.mark.parametrize("kinds", [CONF.kinds, ("never", "year", "week"), ("day",)])
def test_a_kind_is_in_the_list_exactly_when_extend_does_not_refuse_it_by_the_rule(tmp_path, kinds):
    probe = Stand(tmp_path / "probe.db")
    try:
        pids = _cases(probe)
    finally:
        probe.close()
    n = 0
    for pid in pids:
        for kind in kinds:
            # продление меняет подписку — каждому сочетанию свой стенд в том же состоянии
            n += 1
            s = Stand(tmp_path / f"k{n}.db")
            try:
                _cases(s)
                s.conf = replace(s.conf, kinds=tuple(kinds))
                listed = kind in s.sub.extend_kinds(pid)
                try:
                    s.sub.extend(pid, kind, False)
                    refused = False
                except ApiError as e:
                    assert e.name == "failed" and e.data.get("why") in RULE, (pid, kind, e.data)
                    refused = True
                assert listed is not refused, (pid, kind)
            finally:
                s.close()


def test_a_grace_taken_after_the_list_was_read_turns_the_week_into_a_refusal(stand):
    # экран открыт (перечень прочитан), владелец взял отсрочку — прежняя «неделя» больше не даётся
    stand.profile(1, "a", kind="year", days=3)
    assert "week" in stand.sub.extend_kinds(1)
    stand.sub.grace_take(1)
    end = stand.end(1)
    assert end == stand.at + timedelta(days=3 + CONF.grace_days) and CONF.grace_days >= 7
    assert _refused(stand, 1, "week", True) == {"why": DEBT, "days": CONF.grace_days}
    assert stand.end(1) == end and stand.row("client_grace", 1)["grace_pending_cut"] == CONF.grace_days * DAY
