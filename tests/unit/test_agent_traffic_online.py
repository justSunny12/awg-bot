"""«На связи» модуля трафика агента с подставными портами: поле `online` устройства и записи
перечня, границы порога, одно правило и один порог на счётчик такта, перечень и поле.

- рукопожатие не старше порога — на связи; ровно порог — ещё на связи, секундой старше — нет;
  рукопожатия нет или оно из будущего — нет;
- у пары переезда — по самому свежему рукопожатию из двух записей;
- поле устройства считается по часам на момент чтения; перечень — по моменту опроса, а поле
  записи перечня — снова по часам;
- порог — настройка на момент вызова: сменили — счётчик такта, перечень и поле следуют все трое.

Цена ошибки: порог, оставшийся у одного из трёх прежним, — цифра на главной, список по ссылке и
значок устройства говорят разное об одном устройстве; «ровно порог» по-разному — устройство
мигает между экранами на границе.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.traffic import _poll
from tests.trafficstand import T0, Stand

pytestmark = pytest.mark.unit

NOW = int(T0.timestamp())
LIMIT = 300


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "bot.db")
    yield s
    s.close()


def _seen(st, device: int, at: int | None) -> None:
    st.devices.rows[device] = replace(st.devices.rows[device], last_handshake=at)


def _one(st):
    p = st.profile()
    return p, st.device(p)


# ── правило ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("age, online", [(0, True), (1, True), (LIMIT - 1, True), (LIMIT, True),
                                         (LIMIT + 1, False), (10 * LIMIT, False), (-1, False), (-LIMIT, False)])
def test_the_rule_at_the_edges_of_the_threshold(age, online):
    assert _poll.on_air(NOW - age, NOW, LIMIT) is online


@pytest.mark.parametrize("handshake", [None, 0])
def test_no_handshake_is_not_online(handshake):
    assert _poll.on_air(handshake, NOW, LIMIT) is False


# ── поле устройства ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("age, online", [(10, True), (LIMIT, True), (LIMIT + 1, False), (-5, False)])
def test_the_device_field_follows_the_rule_at_the_edges(st, age, online):
    p, d = _one(st)
    _seen(st, d, NOW - age)
    assert st.traffic.of_device(d).online is online
    assert [u.online for u in st.traffic.of_devices(p)] == [online]


def test_a_device_never_seen_is_not_online_and_has_no_moment(st):
    p, d = _one(st)
    got = st.traffic.of_device(d)
    assert (got.online, got.last_handshake) == (False, None)
    assert [u.online for u in st.traffic.of_devices(p)] == [False]


def test_a_migration_pair_is_online_by_its_freshest_handshake(st):
    p = st.profile()
    old = st.device(p)
    twin = st.device(p, twin_of=old)
    _seen(st, old, NOW - 10 * LIMIT)
    _seen(st, twin, NOW - 5)
    assert st.traffic.of_device(old).online is True
    assert [u.online for u in st.traffic.of_devices(p)] == [True]
    _seen(st, twin, NOW - LIMIT - 1)
    assert st.traffic.of_device(old).online is False


def test_the_device_field_is_counted_by_the_clock_at_the_moment_of_reading(st):
    p, d = _one(st)
    _seen(st, d, NOW - LIMIT + 10)
    st.peer(d, 0, 0, hs=NOW - LIMIT + 10)
    st.traffic.poll()                                    # опрос застал устройство на связи
    assert st.traffic.of_device(d).online is True
    st.tick(11)                                          # к чтению рукопожатие вышло за порог
    assert st.traffic.of_device(d).online is False
    assert [u.online for u in st.traffic.of_devices(p)] == [False]


# ── перечень ────────────────────────────────────────────────────────────────

def test_the_list_keeps_a_record_by_the_poll_moment_and_marks_it_by_the_clock(st):
    _p, d = _one(st)
    st.peer(d, 0, 0, hs=NOW - LIMIT + 10)
    st.traffic.poll()
    assert [(r.device, r.online) for r in st.traffic.online()] == [(d, True)]
    st.tick(11)
    assert [(r.device, r.online) for r in st.traffic.online()] == [(d, False)], \
        "запись в перечне — по моменту опроса; её поле — по часам на момент чтения"


def test_the_list_at_the_edges_of_the_threshold(st):
    p = st.profile()
    ages = {st.device(p): age for age in (0, LIMIT, LIMIT + 1, -1)}
    for d, age in ages.items():
        _seen(st, d, NOW - age)
    assert sorted(ages[r.device] for r in st.traffic.online()) == [0, LIMIT]
    assert all(r.online for r in st.traffic.online())


# ── одно значение на всех ───────────────────────────────────────────────────

def _three(st, p: int, d: int) -> tuple[int, bool, bool, bool]:
    """(счётчик такта, запись в перечне, поле записи перечня, поле устройства) об одном устройстве."""
    polled = st.traffic.poll().online
    listed = [r for r in st.traffic.online() if r.device == d]
    return polled, bool(listed), bool(listed and listed[0].online), st.traffic.of_device(d).online


@pytest.mark.parametrize("limit", [30, 300, 900])
def test_the_poll_count_the_list_and_the_field_share_one_threshold(st, limit):
    p, d = _one(st)
    st.conf = replace(st.conf, online_seconds=limit)
    st.peer(d, 0, 0, hs=NOW - limit)                     # ровно порог: на связи у всех троих
    assert _three(st, p, d) == (1, True, True, True)
    st.peer(d, 0, 0, hs=NOW - limit - 1)                 # секундой старше: ни у кого
    assert _three(st, p, d) == (0, False, False, False)


def test_a_changed_threshold_moves_all_three_at_once(st):
    p, d = _one(st)
    st.peer(d, 0, 0, hs=NOW - 120)
    assert _three(st, p, d) == (1, True, True, True)
    st.conf = replace(st.conf, online_seconds=60)        # настройку сменили — действует со следующего вызова
    assert _three(st, p, d) == (0, False, False, False)
    st.conf = replace(st.conf, online_seconds=120)
    assert _three(st, p, d) == (1, True, True, True)
