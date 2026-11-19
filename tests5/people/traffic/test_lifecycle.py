"""Исполнение портов `devices.Lifecycle` и `users.Dependents` у traffic и операции для модулей агента.

Цена ошибки: удаление устройства или профиля отказывает из-за предела и счётчиков (в 4.2.0 оно проходило
всегда) либо оставляет их — новое устройство на том же номере наследует чужой расход и предел; перевод
устройства теряет его расход за месяц; продление не обнуляет период или обнуляет месяц; приросты,
пришедшие журналом пары, ложатся дважды или на снятую запись; слияние двойника теряет его трафик.
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic.model import Delta
from awgbot.proto.errors import ApiError

from ._make import GB, moment

NOW_MONTH = "2026-01"                                     # месяц часов стенда (`T0`)


def test_a_removed_device_takes_its_counters_and_limit_with_it(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, 500)
    with w.as_(700):
        w.devices.remove(d)                               # удаление проходит, хотя у трафика есть строки
    with pytest.raises(ApiError) as e:
        w.traffic.of_device(d)
    assert e.value.data.get("why") == "no_device"
    assert w.traffic.month(p).month.rx == 0, "расход снятого устройства остался на профиле"


def test_a_device_born_starts_with_nothing(w):
    """Строки ленивые: новое устройство после снятого — без предела и без расхода прежнего."""
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, 500)
    with w.as_(700):
        w.devices.remove(d)
    n = w.dev(p, "New")
    u = w.traffic.of_device(n)
    assert (u.limit, u.month.rx, u.period.rx) == (0, 0, 0)


def test_a_moved_device_keeps_its_counters_and_the_profiles_follow(w):
    w.admin()
    a, b = w.user(700, "A"), w.user(701, "B")
    d = w.dev(a)
    w.use(d, 800)
    with w.as_(1):
        w.devices.move(d, b)
    assert w.month(d) == (800, 0), "перевод устройства потерял его расход"
    assert (w.traffic.month(a).month.rx, w.traffic.month(b).month.rx) == (0, 800), \
        "расход переведённого устройства остался прежнему владельцу"


def test_a_removed_profile_takes_its_quota_and_the_removal_goes_through(w):
    w.admin()
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    assert w.users.remove(p) is True, "квота профиля помешала удалению"
    with pytest.raises(ApiError) as e:
        w.traffic.month(p)
    assert e.value.data.get("why") == "no_profile"


# ── период ───────────────────────────────────────────────────────────────────

def test_the_period_reset_zeroes_the_period_and_keeps_the_month(w):
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 900)
    w.traffic.period_reset(p)
    u = w.traffic.of_device(d)
    assert (u.period.rx, u.month.rx) == (0, 900)
    assert [c["profile"] for c in w.replica.calls_of("period_reset")] == [p]


def test_the_replayed_period_reset_zeroes_the_period(w):
    p = w.user(700)
    d = w.dev(p)
    w.use(d, 900)
    w.traffic.period_replay(p)
    assert w.traffic.of_device(d).period.rx == 0


# ── слияние, журнал пары, сверка ─────────────────────────────────────────────

def test_merge_puts_the_source_counters_into_the_target(w):
    p = w.user(700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    w.use(a, 300)
    w.use(b, 200)
    w.traffic.merge(a, b)
    assert w.month(b) == (500, 0), "трафик двойника потерян при слиянии"
    assert [(c["source"], c["target"]) for c in w.replica.calls_of("merged")] == [(a, b)]


def test_journal_deltas_land_as_a_poll_would_and_skip_gone_records(w):
    p = w.user(700)
    d = w.dev(p)
    hs = moment(w.clock.now())
    got = w.traffic.deltas_apply([Delta(device=d, rx=100, tx=40, rf_rx=0, rf_tx=0, handshake=hs),
                                  Delta(device=999, rx=5, tx=5, rf_rx=0, rf_tx=0, handshake=None)], NOW_MONTH)
    assert got.rows == 1, "прирост снятой записи посчитан приложенным"
    u = w.traffic.of_device(d)
    assert (u.month.rx, u.month.tx, u.period.rx, u.last_handshake) == (100, 40, 100, hs)


def test_journal_deltas_do_not_echo_back_to_the_journal(w):
    p = w.user(700)
    d = w.dev(p)
    w.traffic.deltas_apply([Delta(device=d, rx=100, tx=40, rf_rx=0, rf_tx=0, handshake=None)], NOW_MONTH)
    assert all(x.device != d for c in w.replica.calls_of("noted") for x in c["rows"]), \
        "чужой прирост ушёл журналу пары обратно"


def test_recheck_sets_the_reason_from_the_counters_without_words(w):
    w.tick("traffic.month_catchup")                       # как на старте: месяц счётчиков зафиксирован
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.traffic.deltas_apply([Delta(device=d, rx=GB, tx=0, rf_rx=0, rf_tx=0, handshake=None)], NOW_MONTH)
    w.traffic.recheck([p])
    assert w.reasons(d) == ["traffic_device"]
    assert w.events("traffic").of("evt_traffic_quota_exceeded") == []


def test_recheck_opens_a_device_whose_counters_fell_below_the_limit(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)
    w.traffic.limits_tick()
    w.traffic.month_replay("2026-02")
    w.traffic.recheck([p])
    assert w.reasons(d) == []


# ── уход без архива: устройства не было ──────────────────────────────────────

def test_a_device_whose_peer_did_not_come_up_leaves_without_trouble(w):
    """Пир не встал — `device_leaving(archive=False)`: строки трафика не мешают откату, номер не наследует их."""
    p = w.user(700)
    w.wires.refuse("put")
    with pytest.raises(Exception):                        # noqa: B017 — отказ службы хоста, как есть
        w.dev(p)
    assert w.devices.of_profile(p) == [], "откат добавления не прошёл через трафик"
    w.wires.heal("put")
    n = w.dev(p, "Next")
    assert (w.traffic.of_device(n).limit, w.traffic.of_device(n).month.rx) == (0, 0)


def test_a_discarded_device_takes_its_new_limit_with_it(w):
    """Откат составного действия (`discard`) после записанного предела: строки уходят без архива, удаление проходит."""
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    assert w.devices.discard(d) is True
    with pytest.raises(ApiError) as e:
        w.traffic.of_device(d)
    assert e.value.data.get("why") == "no_device"
