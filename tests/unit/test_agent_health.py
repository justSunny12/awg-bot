"""Модуль здоровья хоста агента (`health`) на подставных службе AWG, замере и
настройках: серии тревог ресурсов, живость и её отметки, простой, метка старта,
обновление по кнопке, перезапуск; правило серий отдельно.

Цена ошибки: «взведено» по замеру, а не по доставке — тревога, не дошедшая в
упавшую сеть, не повторяется, а первым и единственным словом приходит отбой;
замер без данных, двинувший серию, — ложный отбой или ложная тревога; серия без
потолка — запись на диск каждым спокойным тактом; отметка монитора, записанная
кнопкой обновления, — скачок «упала — поднялась» монитор больше не видит;
первая метка старта, принятая за перезапуск, — лишняя сверка блокировок на
каждом старте; та же метка другой записью — тоже; запись счётчиков, отмеченная
данными, — второй сервер пары получает «снимок устарел» каждым тактом.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.health import _streak
from awgbot.agent.health import api as health_api
from awgbot.agent.health import store as health_store
from awgbot.agent.health.model import HealthNote, Metrics, ResourceNote
from awgbot.agent.health.ops import load
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from tests.healthstand import Stand

pytestmark = pytest.mark.unit

def _m(cpu, ram=10.0, disk=10.0) -> Metrics:
    return Metrics(cpu=load(cpu), ram=load(ram), disk=load(disk))


HIGH = _m(95.0)
LOW = _m(10.0)


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "h.db")
    yield s
    s.close()


# ── правило серий ────────────────────────────────────────────────────────────

def test_the_rule_fires_on_the_streak_and_caps_the_counters():
    counts, words = _streak.Counts(), []
    for _ in range(6):
        counts, word = _streak.advance(counts, True, False, 3)
        words.append(word)
    assert words == [None, None, "high", "high", "high", "high"], "не взведено — слово повторяется"
    assert counts == _streak.Counts(hi=3, lo=0), "серия выше порога не растёт"


def test_the_rule_recovers_only_when_armed_and_resets_the_other_series():
    counts, _ = _streak.advance(_streak.Counts(hi=3, lo=0), False, True, 3)
    assert counts == _streak.Counts(hi=0, lo=1)
    counts, word = _streak.advance(_streak.Counts(hi=0, lo=2), False, True, 3)
    assert word == "recovered"
    assert _streak.advance(_streak.Counts(hi=0, lo=2), False, False, 3)[1] is None, "отбой без тревоги"
    assert _streak.advance(_streak.Counts(hi=2, lo=0), True, True, 3)[1] is None, "взведённая не повторяется"


def test_no_reading_moves_nothing():
    was = _streak.Counts(hi=2, lo=0)
    assert _streak.advance(was, None, False, 3) == (was, None)


def test_a_reading_is_shown_rounded_and_judged_as_measured():
    """Число для текста — округлённое, как его писали прежде; с порогом сравнивается сам замер:
    сотые доли процента, лишнее отброшено."""
    got = [load(v) for v in (79.4, 79.6, 0.4, 100.0, None, "x", True)]
    assert [g and g.shown for g in got] == [79, 80, 0, 100, None, None, None]
    assert [g and g.centi for g in got][2:] == [40, 10000, None, None, None]
    assert load(79.6).centi < 8000 and load(79.999).centi < 8000, "замер ниже порога дотянут до него"
    assert load(80).centi == 8000 and load(80.004).centi == 8000 and load(80.1).centi >= 8000


def test_a_reading_just_under_the_threshold_is_the_norm_though_it_shows_the_threshold(st):
    st.set(cpu=80, streak=2)
    for _ in range(4):
        assert st.health.resources(_m(79.6)) == [], "79,6 при пороге 80 сочтено превышением"
    for _ in range(2):
        notes = st.health.resources(_m(80.0))
    assert [(n.what, n.resource, n.value, n.threshold) for n in notes] == [("high", "cpu", 80, 80)]
    st.health.resource_told("cpu", "high")
    for _ in range(2):
        notes = st.health.resources(_m(79.6))
    assert [(n.what, n.value, n.threshold) for n in notes] == [("recovered", 80, 80)], \
        "отбой называет то же число, что порог: так и было"


# ── ресурсы ──────────────────────────────────────────────────────────────────

def _feed(st, metrics, n):
    return [st.health.resources(metrics) for _ in range(n)]


def test_the_alert_comes_on_the_streak_and_repeats_until_told(st):
    got = _feed(st, HIGH, 3)
    assert got[:2] == [[], []]
    assert got[2] == [ResourceNote(what="high", resource="cpu", value=95, threshold=80, streak=3)]
    assert st.health.resources(HIGH) == got[2], "не доставлено — следующий замер говорит то же"
    st.health.resource_told("cpu", "high")
    assert st.key("res_alert_cpu") == "1"
    assert _feed(st, HIGH, 4) == [[], [], [], []], "взведённая тревога не повторяется"


def test_the_recovery_comes_after_the_streak_of_norm_and_repeats_until_told(st):
    _feed(st, HIGH, 3)
    st.health.resource_told("cpu", "high")
    got = _feed(st, LOW, 3)
    assert got[:2] == [[], []] and [n.what for n in got[2]] == ["recovered"]
    assert got[2][0].value == 10 and got[2][0].resource == "cpu"
    assert st.health.resources(LOW) == got[2]
    st.health.resource_told("cpu", "recovered")
    assert st.key("res_alert_cpu") == "0" and st.health.resources(LOW) == []


def test_a_reading_without_data_moves_no_series(st):
    _feed(st, HIGH, 2)
    for _ in range(5):
        assert st.health.resources(Metrics(cpu=None, ram=load(10), disk=load(10))) == []
    assert st.key("res_hi_cpu") == "2", "нет данных — серия как была"
    assert [n.resource for n in st.health.resources(HIGH)] == ["cpu"]


def test_the_warmup_and_the_switch_move_no_series(st):
    for _ in range(5):
        assert st.health.resources(HIGH, warmup=True) == []
    st.set(alerts_on=False)
    for _ in range(5):
        assert st.health.resources(HIGH) == []
    assert st.key("res_hi_cpu") is None
    st.set(alerts_on=True)
    assert _feed(st, HIGH, 3)[2] != [], "после прогрева — счёт с нуля"


def test_the_threshold_and_the_streak_are_read_on_every_reading(st):
    st.set(cpu=99)
    assert _feed(st, HIGH, 3) == [[], [], []], "95 ниже порога 99"
    st.set(cpu=90, streak=1)
    assert [n.threshold for n in st.health.resources(HIGH)] == [90]


def test_a_quiet_reading_costs_no_commit_and_series_are_counters(st):
    _feed(st, LOW, 3)
    assert st.key("res_lo_cpu") == "3"
    assert set(st.kinds) == {COUNTERS}, "серии — счётчики, не данные"
    n0 = st.kernel.commits
    _feed(st, LOW, 4)
    assert st.kernel.commits == n0 and st.key("res_lo_cpu") == "3", "норма держится — ни одной записи"


# ── живость ──────────────────────────────────────────────────────────────────

def test_observe_tells_the_change_but_not_the_first_reading(st):
    assert st.health.observe(True) == []
    assert st.key(health_store.SERVER_OK) == "1" and st.key(health_store.SHOWN_OK) == "1"
    assert st.health.observe(False) == [HealthNote(what="service_down")]
    assert st.health.observe(False) == []
    assert st.health.observe(True) == [HealthNote(what="service_up")]


def test_observe_writes_the_shown_mark_the_button_left_behind(st):
    st.health.observe(True)
    st.plant(health_store.SHOWN_OK, "0")
    st.health.observe(True)
    assert st.key(health_store.SHOWN_OK) == "1", "шапка показывала бы прошлое нажатие"


def test_the_downtime_alert_comes_once_per_episode_after_the_threshold(st):
    assert st.health.observe(False) == []
    assert st.key(health_store.DOWN_SINCE) == st.clock.moment()
    st.tick(4 * 60)
    assert st.health.observe(False) == []
    st.tick(61)
    assert st.health.observe(False) == [HealthNote(what="service_stayed_down", minutes=5)]
    st.tick(600)
    assert st.health.observe(False) == [], "за простой — один раз"
    assert [n.what for n in st.health.observe(True)] == ["service_up"]
    assert st.key(health_store.DOWN_SINCE) == "" and st.key(health_store.DOWN_TOLD) == ""


def test_the_downtime_threshold_is_read_on_every_reading(st):
    st.health.downtime(False)
    st.tick(120)
    assert st.health.downtime(False) is None
    st.set(down_minutes=1)
    assert st.health.downtime(False) == HealthNote(what="service_stayed_down", minutes=1)


def test_server_ok_answers_from_the_monitor_mark_and_asks_only_without_it(st):
    st.service.alive = False
    assert st.health.server_ok() is False and st.service.asked == 1, "отметки нет — спросить"
    st.health.observe(True)
    assert st.health.server_ok() is True and st.service.asked == 1, "из отметки, без вопроса"
    assert st.health.server_ok(live=True) is False and st.service.asked == 2


def test_a_pending_restart_counts_as_alive(st):
    st.service.alive, st.service.pending = False, True
    assert st.health.server_ok(live=True) is True and st.service.asked == 0


def test_status_shows_the_shown_mark_first_and_the_last_metrics(st):
    assert st.health.status().ok is False and st.health.status().metrics == Metrics(None, None, None)
    st.health.observe(False)
    st.health.show(True)
    st.health.started_put("2026-11-01T09:00:00Z")
    st.health.measure()
    got = st.health.status()
    assert got.ok is True and got.started_at == "2026-11-01T12:00:00+03:00"
    assert got.metrics == Metrics(cpu=load(12.4), ram=load(40.0), disk=load(55.6)) and got.metrics_at == st.clock.moment()


def test_refresh_updates_the_shown_mark_and_the_metrics_only(st):
    st.health.observe(False)
    st.health.started_put("2026-11-01T09:00:00Z")
    got = st.health.refresh()
    assert got.ok is True and st.key(health_store.SHOWN_OK) == "1"
    assert st.key(health_store.SERVER_OK) == "0", "отметку монитора кнопка не трогает"
    assert st.key(health_store.STARTED) == "2026-11-01T09:00:00Z", "метку старта ведёт детект перезапуска"
    assert json.loads(st.key(health_store.METRICS) or "{}")["ts"] == st.clock.moment()


def test_the_snapshot_keeps_the_panel_lines_and_its_age(st):
    st.health.measure()
    st.tick(90)
    snap = st.health.snapshot()
    assert snap is not None and snap["ram_free_mb"] == 100 and snap["age_seconds"] == 90
    st.plant(health_store.METRICS, "{not json")
    assert st.health.snapshot() is None


# ── метка старта ─────────────────────────────────────────────────────────────

def test_the_first_start_mark_is_recorded_but_is_no_restart(st):
    assert st.health.started_put("2026-11-01T09:00:00Z") is False
    assert st.key(health_store.STARTED) == "2026-11-01T09:00:00Z"
    assert st.health.started_put("2026-11-01T09:00:00Z") is False


def test_a_new_start_mark_is_a_restart(st):
    st.health.started_put("2026-11-01T09:00:00Z")
    assert st.health.started_put("2026-11-02T09:00:00Z") is True
    assert st.key(health_store.STARTED) == "2026-11-02T09:00:00Z"


def test_the_same_moment_written_otherwise_is_no_restart(st):
    st.health.started_put("2026-11-01T09:00:00Z")
    assert st.health.started_put("2026-11-01T12:00:00+03:00") is False
    assert st.key(health_store.STARTED) == "2026-11-01T09:00:00Z", "запись прежняя — не трогаем"


def test_an_empty_start_mark_writes_nothing(st):
    assert st.health.started_put("") is False and st.key(health_store.STARTED) is None


# ── перезапуск ───────────────────────────────────────────────────────────────

def test_a_refused_restart_is_unavailable_with_the_answer(st):
    st.health.restart_awg()
    assert st.service.restarts == 1
    st.service.refuse = "DUMMY-refusal"
    with pytest.raises(ApiError) as e:
        st.health.restart_awg()
    assert e.value.name == "unavailable" and e.value.data == {"via": "core", "detail": "DUMMY-refusal"}


# ── провод ───────────────────────────────────────────────────────────────────

def test_the_module_answers_over_the_wire(st):
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), greeter=None,
                   actor_rules={"bot": ("telegram:",)}, idem=DbIdem(st.kernel), on_act=ActionLog(st.kernel).on_act,
                   read_scope=st.kernel.snapshot)
    d.add("health", health_api.Api, st.health)
    s = Session("bot")
    for _ in range(2):
        st.health.resources(HIGH)
    calls = [("health.resources", {"metrics": {"cpu": {"shown": 95, "centi": 9500}, "ram": {"shown": 10, "centi": 1000},
                                              "disk": {"shown": 10, "centi": 1000}}}),
             ("health.resource_told", {"resource": "cpu", "what": "high"}),
             ("health.observe", {"ok": True}),
             ("health.status", {})]
    answers = [d.handle(s, Request(m, p, Meta("telegram:100", idem=f"k{n}"), n))[0] for n, (m, p) in enumerate(calls, 1)]
    assert all(a is not None and a.error is None for a in answers), answers
    assert answers[0].result == [{"what": "high", "resource": "cpu", "value": 95, "threshold": 80, "streak": 3}]
    assert st.key("res_alert_cpu") == "1" and answers[3].result["ok"] is True


def test_the_bare_mark_writes_the_monitor_mark_only(st):
    """Старт процесса и такт гостевого экземпляра ставят одну отметку монитора — без скачка,
    показа и счёта простоя, как прежде."""
    st.health.mark(False)
    assert st.health.last_ok() is False
    assert st.health.observe(False) == [], "после голой отметки монитор увидел скачок или начатый простой"
    st.tick(3600)
    assert [n.what for n in st.health.observe(False)] == ["service_stayed_down"], \
        "простой отсчитан не от первого замера монитора"


def test_the_note_carries_the_streak_as_it_is_set(st):
    st.set(streak=0)
    [note] = st.health.resources(HIGH)
    assert (note.what, note.streak) == ("high", 0), "длина серии в слове — не та, что в настройках"
