"""Живое чтение юнита обвязки (`unit`) и одно правило «обвязка запускается» у владельца: прогон идёт либо запуск
ждёт очереди systemd (юнит `inactive` / `failed` с заданием). Тем же правилом судят замок перевыставления и обход.

Цена ошибки: после загрузки запуск обвязки стоит в очереди за подъёмом аплинка, юнит при этом `inactive` — без
задания в правиле первый такт монитора замеряет шлюз без таблицы («шлюз открыт»), перевыставление рвёт ещё не
начавшийся прогон и закрывает окно троттлинга, обход показывает обвязку остановленной.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import ACTIVATING
from tests5.kit import refused

from ._make import UNIT, Scene, host_stand


@pytest.mark.parametrize("active", ["inactive", "failed"])
def test_a_stopped_unit_with_a_queued_job_is_starting(tmp_path, active):
    st, scene = host_stand(tmp_path, Scene(unit=active, unit_job=True))
    assert st.api.unit() == "activating"
    assert scene.calls("unit.state") == [{"name": UNIT}], "чтение юнита — не одно"


@pytest.mark.parametrize("active, want", [("inactive", "inactive"), ("failed", "failed"), ("active", "active"),
                                          ("activating", "activating")])
def test_without_a_job_the_unit_word_is_its_state(tmp_path, active, want):
    st, _ = host_stand(tmp_path, Scene(unit=active))
    assert st.api.unit() == want


def test_a_job_on_a_running_unit_changes_nothing(tmp_path):
    st, _ = host_stand(tmp_path, Scene(unit="active", unit_job=True))
    assert st.api.unit() == "active"


def test_a_refused_or_silent_read_is_unknown(tmp_path):
    scene = Scene(unit_seq=[""])
    scene.fail("unit.state")
    st, _ = host_stand(tmp_path, scene)
    assert st.api.unit() == "unknown", "служба хоста отказала, а слово не «не узнать»"
    assert st.api.unit() == "unknown", "systemd промолчал, а слово не «не узнать»"


def test_a_reassert_over_a_queued_start_is_busy_and_keeps_the_throttle_window_open(tmp_path):
    scene = Scene(unit="inactive", unit_job=True)
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.reassert, "repair")
    assert (e.name, e.data.get("why")) == ("busy", ACTIVATING), (e.name, e.data)
    assert "link.gw_reassert" not in scene.ops(), "перевыставление поверх стоящего запуска"
    scene.unit_job = False
    assert st.api.reassert("tg_ranges", throttled=True).state == "done", "отказ закрыл окно троттлинга"
    assert scene.ops().count("link.gw_reassert") == 1


def test_the_probe_shows_a_queued_start_as_starting(tmp_path):
    st, _ = host_stand(tmp_path, Scene(unit="inactive", unit_job=True))
    assert st.api.probe().plumbing.unit == "activating"
