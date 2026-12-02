"""Первый такт монитора после старта процесса ждёт обвязку: пока юнит обвязки запускается или его состояние не
прочитано, такт ничего не замеряет и просит повтор через пять секунд; не дольше 15 минут от старта; дальше такты
судят как всегда.

Цена ошибки: служба хоста больше не идёт после юнита обвязки — такт, замеривший шлюз до её таблицы, первым
сообщением после каждой перезагрузки говорит, что таблицы нет и шлюз открыт; такт, ждавший без предела, —
монитор молчит всю зависшую попытку обвязки; ждущий и второй такт — сбой перезапущенной обвязки замечен поздно.
"""
from __future__ import annotations

import pytest

from ._make import mon_stand, restart, tick

LINK_UNIT = "awg-link-gw.service"
STEP_MIN = 5 / 60                                # повтор первого такта — через пять секунд


def _measured(scene) -> bool:
    return "gw.host.probe" in scene.ops()


def _unit_reads(scene) -> list[dict]:
    return [c.args for c in scene.host.calls if c.op == "unit.state"]


@pytest.mark.parametrize("unit", ["activating", None, ""], ids=["activating", "refused", "systemd_silent"])
def test_the_first_tick_measures_nothing_while_the_plumbing_starts_and_asks_again_in_five_seconds(tmp_path, unit):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = unit
    at = tick(st, scene)
    assert scene.ops() == [], f"такт до обвязки звал соседей: {scene.ops()}"
    assert at == scene.clock.clock.after(5), f"повтор не через пять секунд: {at}"
    assert _unit_reads(scene) == [{"name": LINK_UNIT}]


@pytest.mark.parametrize("left", ["active", "failed"])
def test_the_first_tick_measures_once_the_plumbing_left_activating(tmp_path, left):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene)
    assert not _measured(scene)
    scene.link_unit = left
    tick(st, scene, STEP_MIN)
    assert _measured(scene), "юнит вышел из activating, а замера нет"
    assert scene.ops()[-2:] == ["gw.cfg.tick", "gw.keep.tick"], "шаги после замера не прошли"


def test_after_15_minutes_from_the_start_the_first_tick_measures_with_the_plumbing_still_starting(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene)
    tick(st, scene, 11.9)                         # 14,9 минуты от старта
    assert not _measured(scene), "до 15 минут такт не ждёт обвязку"
    at = tick(st, scene, 0.1)
    assert _measured(scene), "15 минут прошли, а замера нет"
    assert at is None


def test_the_second_tick_does_not_wait_for_the_plumbing_and_a_restart_waits_again(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene)
    assert not _measured(scene)
    scene.link_unit = "active"
    tick(st, scene, STEP_MIN)
    assert _measured(scene)
    reads = len(_unit_reads(scene))
    scene.clear()
    scene.link_unit = "activating"
    tick(st, scene)
    assert _measured(scene), "второй такт ждёт обвязку"
    assert len(_unit_reads(scene)) == reads, "второй такт читал юнит обвязки"
    scene.clear()
    st2 = restart(st, scene)
    tick(st2, scene)
    assert not _measured(scene), "первый такт нового процесса не ждёт обвязку"
