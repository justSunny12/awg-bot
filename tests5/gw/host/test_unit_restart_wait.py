"""Упавший прогон обвязки, ждущий своего перезапуска (`Restart=on-failure`): systemd показывает `activating` без
задания с итогом отказа. Прогона нет — слово модуля `failed`: перевыставление («🚑 Восстановить») и транзакция
документа с сервера идут, первый такт монитора не ждёт (он ждёт только `activating` / `unknown`), проверка `guard`
красная. Тот же юнит под заданием systemd — прогон идёт: «занято», как прежде.

Цена ошибки: красная `guard` ведёт к «🚑 Восстановить», а нажатие получает «обвязка ещё запускается»; при обвязке,
падающей на каждом прогоне, юнит почти всё время в этой паузе — правки с сервера и починка заперты.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import ACTIVATING
from tests5.kit import refused

from ._make import LINK_KA, Scene, env_put, host_stand, link_conf

NEW_ADMIN = "198.51.100.70"


def _waiting(job: bool = False) -> Scene:
    scene = Scene(unit="activating", unit_result="exit-code", unit_job=job)

    def started(**_: object) -> None:
        scene.unit, scene.unit_result = "active", "success"
    scene.on("link.gw_reassert", started)
    return scene


@pytest.mark.parametrize("result", ["exit-code", "timeout"])
def test_a_failed_run_waiting_for_its_restart_is_failed_not_starting(tmp_path, result):
    st, _ = host_stand(tmp_path, Scene(unit="activating", unit_result=result))
    assert st.api.unit() == "failed"
    assert st.api.probe().plumbing.unit == "failed"


@pytest.mark.parametrize("scene", [Scene(unit="activating", unit_result="exit-code", unit_job=True),
                                   Scene(unit="activating", unit_result="success")], ids=["job", "success"])
def test_a_run_under_a_job_or_with_a_clean_result_is_still_starting(tmp_path, scene):
    st, _ = host_stand(tmp_path, scene)
    assert st.api.unit() == "activating"


def test_repair_restarts_a_failed_run_waiting_for_its_restart(tmp_path):
    scene = _waiting()
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "done"
    assert scene.ops().count("link.gw_reassert") == 1


def test_repair_over_a_queued_restart_is_still_busy(tmp_path):
    scene = _waiting(job=True)
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.reassert, "repair")
    assert (e.name, e.data.get("why")) == ("busy", ACTIVATING), (e.name, e.data)
    assert "link.gw_reassert" not in scene.ops()


def test_a_server_document_is_applied_over_a_failed_run_waiting_for_its_restart(tmp_path):
    scene = _waiting()
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert got.state == "ok", got
    assert "link.gw_reassert" in scene.ops()


def test_a_server_document_over_a_queued_restart_is_still_busy_and_touches_nothing(tmp_path):
    scene = _waiting(job=True)
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.apply, env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (e.name, e.data.get("why")) == ("busy", ACTIVATING), (e.name, e.data)
    assert scene.writes() == []
