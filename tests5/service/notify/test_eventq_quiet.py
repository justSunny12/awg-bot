"""Тихие часы: признак `quiet` («доставить без звука») у строки и сводки, который считает очередь при выдаче.

Цена ошибки: уведомление будит ночью, хотя тихие часы включены; срочная тревога приходит без звука и её
не замечают до утра; бот и терминал расходятся, звучит ли одна и та же строка; правка тихих часов
действует только после перезапуска; окно считается в чужом поясе и сдвинуто на часы.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.notify.eventq import _quiet
from awgbot.agent.notify.eventq.model import QUIET_END, QUIET_ON, QUIET_START
from awgbot.proto import events_load
from tests5.kit import FakeClock

from . import _make

# записи каталога, из которых тест берёт нужную срочность (выбор — по срочности каталога, не по имени)
KNOWN = ("evt_gateway_uplink_down", "evt_gateway_link_keys_failed", "evt_interface_service_down")
URGENCIES = ("silent", "normal", "critical")


def _kind(urgency: str) -> str:
    found = [k for k in KNOWN if events_load.catalog()[k].resolved("").urgency == urgency]
    assert found, f"среди {KNOWN} нет записи срочности {urgency}"
    return found[0]


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, 16, hour, minute, tzinfo=STORE_TZ)


def _stand(tmp_path, at: datetime, *, on: bool = True, start: int = 20, end: int = 7, tz: str = "Europe/Moscow"):
    st = _make.queue_stand(tmp_path, clock=FakeClock(at), tz=tz,
                           settings={QUIET_ON.key: on, QUIET_START.key: start, QUIET_END.key: end})
    admin = _make.participant(1, _make.ADAPTER, roles=("admin",))
    st.people.add(admin, admin=True)
    return st


def _emit(st, urgency: str) -> int:
    """Строка нужной срочности: `silent` — выпуском «без звука» несрочной записи."""
    if urgency == "silent":
        seq, = st.emit(_kind("normal"), quiet=True)
    else:
        seq, = st.emit(_kind(urgency))
    return int(seq)


def _quiet_of_one(st) -> tuple[bool, bool]:
    (by_wait,) = st.api.wait("telegram", timeout_s=0).events
    (by_list,) = st.api.waiting("telegram")
    return by_wait.quiet, by_list.quiet


# ── договор: правило строки одно для `wait` и `waiting` ──────────────────────

@pytest.mark.parametrize("urgency", URGENCIES)
@pytest.mark.parametrize("hour, calm", [(23, True), (12, False)])
def test_quiet_of_a_row_is_the_rule_and_the_same_in_wait_and_waiting(tmp_path, urgency, hour, calm):
    st = _stand(tmp_path, _at(hour))
    _emit(st, urgency)
    (event,) = st.api.waiting("telegram")
    assert event.urgency == urgency
    want = {"silent": True, "normal": calm, "critical": False}[urgency]
    assert _quiet_of_one(st) == (want, want), "строка звучит не по правилу или по-разному в wait и waiting"
    st.kernel.close()


@pytest.mark.parametrize("on, hour", [(False, 23), (True, 12), (False, 12)])
def test_a_silent_row_is_quiet_with_quiet_hours_off_and_by_day(tmp_path, on, hour):
    st = _stand(tmp_path, _at(hour), on=on)
    _emit(st, "silent")
    assert _quiet_of_one(st) == (True, True)
    st.kernel.close()


def test_a_critical_row_sounds_inside_quiet_hours(tmp_path):
    st = _stand(tmp_path, _at(2))
    _emit(st, "critical")
    assert _quiet_of_one(st) == (False, False), "срочное приглушено ночью"
    st.kernel.close()


# ── окно тихих часов для несрочного ──────────────────────────────────────────

@pytest.mark.parametrize("start, end, hour, minute, calm", [
    (20, 7, 23, 0, True), (20, 7, 6, 59, True), (20, 7, 7, 0, False), (20, 7, 19, 59, False), (20, 7, 20, 0, True),
    (1, 5, 0, 59, False), (1, 5, 1, 0, True), (1, 5, 4, 59, True), (1, 5, 5, 0, False),
    (9, 9, 9, 0, False), (9, 9, 3, 0, False), (9, 9, 21, 0, False),
])
def test_a_normal_row_is_quiet_only_inside_the_window(tmp_path, start, end, hour, minute, calm):
    st = _stand(tmp_path, _at(hour, minute), start=start, end=end)
    _emit(st, "normal")
    assert _quiet_of_one(st) == (calm, calm)
    st.kernel.close()


def test_a_normal_row_is_never_quiet_with_quiet_hours_off(tmp_path):
    st = _stand(tmp_path, _at(23), on=False)
    _emit(st, "normal")
    assert _quiet_of_one(st) == (False, False)
    st.kernel.close()


def test_the_window_is_counted_in_the_display_zone(tmp_path):
    """19:30 по Москве — 21:30 в UTC+5: окно 20…7 одно, ответ разный."""
    moment = datetime(2026, 1, 15, 19, 30, tzinfo=STORE_TZ)
    answers = []
    for i, tz in enumerate(("Europe/Moscow", "UTC+5")):
        path = tmp_path / str(i)
        path.mkdir()
        st = _stand(path, moment, tz=tz)
        _emit(st, "normal")
        answers.append(_quiet_of_one(st))
        st.kernel.close()
    assert answers == [(False, False), (True, True)]


def test_an_unreadable_display_zone_falls_back_to_the_store_zone(tmp_path):
    st = _stand(tmp_path, _at(23), tz="UTC+25")
    _emit(st, "normal")
    assert _quiet_of_one(st) == (True, True)
    st.kernel.close()


def test_a_change_of_quiet_hours_is_seen_on_the_next_handout(tmp_path):
    st = _stand(tmp_path, _at(23), on=False)
    _emit(st, "normal")
    assert _quiet_of_one(st) == (False, False)
    st.conf.change(QUIET_ON.key, True)
    assert _quiet_of_one(st) == (True, True), "правка тихих часов не видна без пересборки"
    st.kernel.close()


# ── сводка ───────────────────────────────────────────────────────────────────

def _digest(st, urgency: str):
    for _ in range(11):
        _emit(st, urgency)
    st.clock.shift(minutes=2)
    batch = st.api.wait("telegram", timeout_s=0)
    (digest,) = batch.digests
    assert batch.events == () and len(digest.seqs) == 11
    return digest


@pytest.mark.parametrize("hour, calm", [(23, True), (12, False)])
def test_a_digest_of_normal_rows_is_quiet_only_inside_the_window(tmp_path, hour, calm):
    st = _stand(tmp_path, _at(hour))
    assert _digest(st, "normal").quiet is calm
    st.kernel.close()


@pytest.mark.parametrize("on", [True, False])
def test_a_digest_of_silent_rows_only_is_quiet_by_day(tmp_path, on):
    st = _stand(tmp_path, _at(12), on=on)
    assert _digest(st, "silent").quiet is True
    st.kernel.close()


# ── единицы ──────────────────────────────────────────────────────────────────

WINDOWS = {(20, 7): {20, 21, 22, 23, 0, 1, 2, 3, 4, 5, 6}, (1, 5): {1, 2, 3, 4}, (9, 9): set()}


@pytest.mark.parametrize("start, end", list(WINDOWS))
def test_window_table(start, end):
    inside = {h for h in range(24) if _quiet.window(True, start, end, h)}
    assert inside == WINDOWS[(start, end)]
    assert not any(_quiet.window(False, start, end, h) for h in range(24)), "выключенные тихие часы действуют"


def test_quiet_rule_table():
    got = {(u, c): _quiet.quiet(u, c) for u in URGENCIES for c in (True, False)}  # type: ignore[arg-type]
    assert got == {("silent", True): True, ("silent", False): True, ("normal", True): True,
                   ("normal", False): False, ("critical", True): False, ("critical", False): False}
