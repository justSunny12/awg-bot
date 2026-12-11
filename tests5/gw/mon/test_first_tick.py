"""Первый такт монитора после старта процесса ждёт обвязку: пока она запускается (прогон идёт или запуск ждёт
очереди systemd — слово `gw.host.unit()`) или её состояние не узнать, такт ничего не замеряет и просит повтор не
раньше пяти секунд; не дольше 15 минут от сборки по монотонным часам; дальше такты судят как всегда.

Цена ошибки: служба хоста больше не идёт после юнита обвязки — такт, замеривший шлюз до её таблицы, первым
сообщением после каждой перезагрузки говорит, что таблицы нет и шлюз открыт; такт, ждавший без предела, —
монитор молчит всю зависшую попытку обвязки; ждущий и второй такт — сбой перезапущенной обвязки замечен поздно;
срок по стенным часам — скачок времени при синхронизации на загрузке обрывает ожидание сразу; монитор со своим
чтением юнита — второе правило «запускается», которое разойдётся с замком перевыставления `gw.host`.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from awgbot.agent.gw.mon.jobs import FIRST_WAIT_S

from ._make import mon_stand, restart, tick

ROOT = Path(__file__).resolve().parents[3]
STEP_MIN = 5 / 60                                # повтор первого такта — не раньше пяти секунд


class Mono:
    """Свои монотонные часы сборки: идут только по `shift`, стенные их не двигают."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def shift(self, seconds: float) -> None:
        self.now += seconds


def _measured(scene) -> bool:
    return "gw.host.probe" in scene.ops()


def _asked(scene) -> int:
    return scene.ops().count("gw.host.unit")


@pytest.mark.parametrize("unit", ["activating", "unknown"])
def test_the_first_tick_measures_nothing_while_the_plumbing_starts_and_asks_again_not_before_five_seconds(
        tmp_path, unit):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = unit
    at = tick(st, scene)
    assert scene.ops() == ["gw.host.unit"], f"такт до обвязки звал соседей: {scene.ops()}"
    assert at == scene.clock.clock.after(5), f"повтор не через пять секунд: {at}"


@pytest.mark.parametrize("left", ["active", "failed", "inactive"])
def test_the_first_tick_measures_once_the_plumbing_is_not_starting(tmp_path, left):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene)
    assert not _measured(scene)
    scene.link_unit = left
    tick(st, scene, STEP_MIN)
    assert _measured(scene), f"юнит {left}, а замера нет"
    assert scene.ops()[-2:] == ["gw.cfg.tick", "gw.keep.tick"], "шаги после замера не прошли"


@pytest.mark.parametrize("unit", ["inactive", "failed"])
def test_a_stopped_or_absent_plumbing_is_measured_by_the_very_first_tick(tmp_path, unit):
    """`failed` — и упавший прогон, ждущий перезапуска (`gw.host.unit`): прогона нет, ждать нечего."""
    st, scene = mon_stand(tmp_path)
    scene.link_unit = unit
    assert tick(st, scene) is None
    assert _measured(scene), "юнита нет или он остановлен, а первый такт ждёт"


def test_the_monitor_does_not_ask_the_host_service_about_the_unit_itself(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene)
    scene.link_unit = "active"
    tick(st, scene, STEP_MIN)
    assert _measured(scene) and _asked(scene) == 2
    assert [c for c in scene.host.calls if c.op.startswith("unit.")] == [], "монитор читал юнит мимо gw.host"


def test_after_15_minutes_from_the_start_the_first_tick_measures_with_the_plumbing_still_starting(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene)
    tick(st, scene, 11.9)                         # 14,9 минуты от старта
    assert not _measured(scene), "до 15 минут такт не ждёт обвязку"
    at = tick(st, scene, 0.1)
    assert _measured(scene), "15 минут прошли, а замера нет"
    assert at is None


def test_a_jump_of_the_wall_clock_does_not_end_the_wait(tmp_path):
    mono = Mono()
    st, scene = mon_stand(tmp_path, monotonic=mono)
    scene.link_unit = "activating"
    tick(st, scene, 120)                          # стенные часы — на два часа вперёд, монотонные стоят
    assert not _measured(scene), "скачок стенных часов оборвал ожидание обвязки"
    mono.shift(FIRST_WAIT_S - 1)
    tick(st, scene, 0)
    assert not _measured(scene)


def test_the_wait_ends_by_the_monotonic_clock_with_the_wall_clock_standing(tmp_path):
    mono = Mono()
    st, scene = mon_stand(tmp_path, monotonic=mono)
    scene.link_unit = "activating"
    tick(st, scene, 0)
    assert not _measured(scene)
    mono.shift(FIRST_WAIT_S)
    assert tick(st, scene, 0) is None
    assert _measured(scene), "15 минут монотонных прошли, а замера нет"


def test_the_second_tick_does_not_wait_for_the_plumbing_and_a_restart_waits_again(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene)
    assert not _measured(scene)
    scene.link_unit = "active"
    tick(st, scene, STEP_MIN)
    assert _measured(scene)
    scene.clear()
    scene.link_unit = "activating"
    tick(st, scene)
    assert _measured(scene), "второй такт ждёт обвязку"
    assert _asked(scene) == 0, "второй такт спрашивал о юните обвязки"
    scene.clear()
    st2 = restart(st, scene)
    tick(st2, scene)
    assert not _measured(scene), "первый такт нового процесса не ждёт обвязку"


def test_the_wait_limit_is_the_start_limit_of_the_plumbing_unit():
    """Ждать дольше, чем systemd даёт прогону обвязки, незачем; меньше — замер посреди законного прогона."""
    text = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    unit = text[text.index("ExecStart=$SELF --apply"):]
    m = re.search(r"^TimeoutStartSec=(\d+)min$", unit, re.M)
    assert m is not None, "у юнита обвязки нет TimeoutStartSec в минутах"
    assert FIRST_WAIT_S == int(m.group(1)) * 60
