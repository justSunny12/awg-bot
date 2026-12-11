"""Серия тревоги обвязки и прогоны юнита по таблице замера: прогон после отказа (`retrying`) — замер, и плохой
(проверка `guard` красная), тревога — на N-м такте; первый прогон (`activating`: после загрузки или ручного
перезапуска посреди прогона) — замера нет, серия стоит в обе стороны; «🚑» в паузе счётчик systemd не обнуляет — такт
после него снова видит `retrying`, отбоя нет. Первый такт процесса прогон после отказа не ждёт.

Цена ошибки: 9 минут отказов при такте в минуту — без тревоги (серия обнулялась на каждом такте, заставшем попытку);
отбой «обвязка восстановлена» от одного такта посреди первого прогона, когда таблица и цепочки ещё не итог.
"""
from __future__ import annotations

from awgbot.agent.gw.model import Note

from ._make import ARMED, ack, chk, mon_stand, tick, warm

ALARM = "evt_gateway_plumbing_broken"
CLEAR = "evt_gateway_plumbing_restored"
RED = (chk("guard", False, note=Note("failed", names=("awg-link-gw.service",))), chk("chains", True),
       chk("ip_forward", True))
GREEN = (chk("chains", True), chk("ip_forward", True))
ABSENT = (chk("guard", False, note=Note("absent")), chk("ip_forward", True))


def _armed(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.plumb_unit, scene.checks = "retrying", RED
    for _ in range(scene.streak):
        tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == [ALARM], st.events.kinds()
    ack(st, ARMED, ALARM, "", dict(st.events.of(ALARM)[-1].fields))
    st.events.clear()
    return st, scene


def test_a_retrying_run_counts_red_and_alarms_on_the_streak(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.plumb_unit, scene.checks = "retrying", RED
    for _ in range(scene.streak - 1):
        tick(st, scene)
    assert st.events.kinds() == []
    tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == [ALARM], st.events.kinds()


def test_pause_and_retrying_runs_in_turn_build_one_streak(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.checks = RED
    for unit in ("failed", "retrying")[:scene.streak]:
        scene.plumb_unit = unit
        tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == [ALARM], st.events.kinds()


def test_a_first_run_is_no_measure_and_does_not_start_a_streak(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.plumb_unit, scene.checks = "activating", ABSENT
    for _ in range(scene.streak + 2):
        tick(st, scene)
    assert st.events.kinds() == [], "первый прогон обвязки дал тревогу"


def test_a_first_run_neither_clears_nor_repeats_an_armed_alarm(tmp_path):
    """Ручной перезапуск посреди прогона обнуляет счётчик — такты этого прогона видят `activating` с зелёными
    цепочками; отбой ждёт серии нормы после прогона, а не тактов посреди него."""
    st, scene = _armed(tmp_path)
    scene.plumb_unit = "activating"
    for checks in (GREEN, GREEN, GREEN, RED, GREEN):
        scene.checks = checks
        tick(st, scene)
    assert st.events.kinds() == [], st.events.kinds()


def test_a_repair_in_the_pause_brings_no_false_clear(tmp_path):
    """«🚑» или такт перевыставил обвязку в паузе: счётчик держится, следующий такт видит `retrying` и красную
    `guard`."""
    st, scene = _armed(tmp_path)
    for unit in ("failed", "retrying", "failed", "retrying", "retrying"):
        scene.plumb_unit = unit
        tick(st, scene)
    assert st.events.kinds() == [], st.events.kinds()


def test_the_series_clears_after_the_streak_of_active(tmp_path):
    st, scene = _armed(tmp_path)
    scene.plumb_unit, scene.checks = "active", GREEN
    for _ in range(scene.streak):
        tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == [CLEAR], st.events.kinds()


def test_the_first_tick_does_not_wait_out_a_retrying_run(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "retrying"
    assert tick(st, scene) is None
    assert "gw.host.probe" in scene.ops(), "первый такт ждёт прогон после отказа"


def test_systemd_257_repair_in_the_pause_is_a_first_run_and_brings_no_false_clear(tmp_path):
    """С systemd 257 «🚑» в паузе обнуляет счётчик: такт видит первый прогон с зелёными цепочками — замера нет."""
    st, scene = _armed(tmp_path)
    for unit, checks in (("failed", RED), ("activating", GREEN), ("failed", RED), ("activating", GREEN),
                         ("activating", GREEN)):
        scene.plumb_unit, scene.checks = unit, checks
        tick(st, scene)
    assert st.events.kinds() == [], st.events.kinds()
