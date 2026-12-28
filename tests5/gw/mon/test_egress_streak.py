"""Серия тревоги «шлюз не выходит наружу» в простое линка: двигает её новый замер, а не прежняя неудача из кэша;
после неудачной пробы следующий такт пробует заново, не дожидаясь срока простоя.

Цена ошибки: одна неудачная проба, сосчитанная дважды, — тревога «РФ-доступ не работает» от случайной заминки;
проба по сроку простоя после неудачи — о лежащем выходе узнают не вторым тактом, а через четверть часа.
"""
from __future__ import annotations

from ._make import ARMED, STEP, ack, mon_stand, tick, ticks

DOWN, UP = "evt_gateway_uplink_down", "evt_gateway_uplink_up"
IDLE_OUT = 30                                    # минут: срок простоя (3 мин × 4) вышел при любом сдвиге


def _said(st) -> list[str]:
    return [k for k, _ in st.events.kinds()]


def _idle(tmp_path):
    """Линк в простое, выход наружу есть, срок следующей пробы ещё не вышел."""
    st, scene = mon_stand(tmp_path)
    ticks(st, scene, 2)
    st.events.clear()
    scene.clear()
    return st, scene


def test_one_failed_probe_followed_by_success_is_no_alarm(tmp_path):
    st, scene = _idle(tmp_path)
    scene.net.ok = False
    tick(st, scene, IDLE_OUT)
    assert scene.net.rounds() == 1 and st.api.state().egress_ok is False, "проба не прошла не так, как задумано"
    scene.net.ok = True
    tick(st, scene)
    assert st.api.state().egress_ok is True, "после неудачи следующий такт не попробовал заново"
    ticks(st, scene, 3)
    assert _said(st) == [], "одна неудачная проба подняла тревогу"


def test_two_failed_probes_in_a_row_are_an_alarm_on_the_second_tick(tmp_path):
    st, scene = _idle(tmp_path)
    scene.net.ok = False
    tick(st, scene, IDLE_OUT)
    assert _said(st) == [], "тревога с первой неудачи"
    tick(st, scene)
    assert scene.net.rounds() == 2, "вторая проба ждёт срока простоя"
    assert _said(st) == [DOWN], "две настоящие неудачи подряд — не тревога на втором такте"


def test_a_failure_taken_from_the_cache_does_not_move_the_streak(tmp_path):
    """Между двумя пробами — такты без счётчиков линка: вердикт прежний, замера нет."""
    st, scene = _idle(tmp_path)
    scene.net.ok = False
    tick(st, scene, IDLE_OUT)
    scene.link_state = "unknown"
    ticks(st, scene, 3)
    assert scene.net.rounds() == 1 and _said(st) == [], "прежняя неудача сосчитана снова"
    scene.link_state = "alive"
    tick(st, scene)
    assert _said(st) == [DOWN]


def test_after_a_success_the_idle_term_is_back(tmp_path):
    st, scene = _idle(tmp_path)
    scene.net.ok = False
    tick(st, scene, IDLE_OUT)
    scene.net.ok = True
    tick(st, scene)
    before = scene.net.rounds()
    ticks(st, scene, 2)                          # шесть минут — меньше нижнего края срока
    assert scene.net.rounds() == before, "после удачи пробы пошли каждым тактом"


def test_return_traffic_after_a_failure_costs_no_probe_and_is_no_alarm(tmp_path):
    st, scene = _idle(tmp_path)
    scene.net.ok = False
    tick(st, scene, IDLE_OUT)
    before = scene.net.rounds()
    scene.tx += STEP
    tick(st, scene)
    assert scene.net.rounds() == before and st.api.state().egress_ok is True
    assert _said(st) == []


def test_success_from_the_cache_still_counts_for_the_recovery(tmp_path):
    st, scene = _idle(tmp_path)
    scene.net.ok = False
    tick(st, scene, IDLE_OUT)
    tick(st, scene)
    (alarm,) = st.events.of(DOWN)
    ack(st, ARMED, alarm.kind, "", dict(alarm.fields))
    st.events.clear()
    scene.net.ok = True
    tick(st, scene)
    before = scene.net.rounds()
    tick(st, scene)
    assert scene.net.rounds() == before and _said(st) == [UP], "отбой ждёт второй пробы"
