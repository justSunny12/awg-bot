"""Перезапуск юнита обвязки, исход которого не узнан (вызов ушёл, ответа нет), и перезапуск при юните, который
запускается: сначала ждём юнит — запускается или не узнать — своё не откатывать и не перезапускать; закончил не
`active` — отказ; стоит `active` — один повтор.

Цена ошибки: включение VPN-транзита ставит пакеты минуты; служба хоста падает посреди `systemctl restart`, а задание
systemd идёт дальше — отказ, принятый за «юнит закончил неудачей», ведёт в откат со вторым перезапуском поверх
идущего прогона (dpkg убит посреди установки); «стоит `active`», принятое за «перезапущен», — ответ «применено» при
обвязке, не прошедшей по новым строкам.
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import ADMIN, LINK_KA, Scene, env_put, host_stand, link_conf, refusal

NEW_ADMIN = "198.51.100.70"
UNSURE = [("unavailable", "closed"), ("unavailable", "io")]


def _lost(scene: Scene, code: str, why: str, after: str | None = None) -> None:
    """Перезапуск ушёл, ответа нет; `after` — каким юнит стоит отныне (`None` — прежним)."""
    scene.reasserts.append(refusal("link.gw_reassert", code, why, ""))
    if after is not None:
        scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", after))


def _restarts(scene: Scene) -> int:
    return scene.ops().count("link.gw_reassert")


# ── «🚑» и такт ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, why", UNSURE)
def test_an_unsure_restart_of_a_starting_unit_is_a_timeout_and_is_not_repeated(tmp_path, code, why):
    scene = Scene()
    _lost(scene, code, why, "activating")
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "timeout"
    assert _restarts(scene) == 1


@pytest.mark.parametrize("code, why", UNSURE)
def test_an_unsure_restart_of_a_standing_unit_is_repeated_once(tmp_path, code, why):
    scene = Scene()
    _lost(scene, code, why)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "done"
    assert _restarts(scene) == 2


def test_an_unsure_restart_twice_with_a_standing_unit_is_failed(tmp_path):
    scene = Scene()
    _lost(scene, "unavailable", "closed")
    scene.reasserts.append(refusal("link.gw_reassert", "unavailable", "closed", ""))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "failed"
    assert _restarts(scene) == 2, "повтор не один"


def test_an_unsure_restart_of_a_unit_that_ended_failed_is_failed(tmp_path):
    scene = Scene()
    _lost(scene, "unavailable", "closed", "failed")
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "failed"
    assert _restarts(scene) == 1


# ── транзакция ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, why", UNSURE)
def test_an_unsure_restart_in_the_transaction_with_a_starting_unit_is_retry_without_rollback(tmp_path, code, why):
    scene = Scene()
    _lost(scene, code, why, "activating")
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("retry", "still_applying"), got
    assert scene.env.admin_ips == (NEW_ADMIN,) and scene.link_text == LINK_KA, "откат поверх идущего прогона"
    assert _restarts(scene) == 1


def test_an_unsure_restart_in_the_transaction_with_a_standing_unit_is_repeated(tmp_path):
    scene = Scene()
    _lost(scene, "unavailable", "closed")
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.changed) == ("ok", ("ADMIN_IPS",)), got
    assert _restarts(scene) == 2, "«стоит active» принято за «перезапущен»"


def test_an_unsure_restart_in_the_transaction_with_a_failed_unit_rolls_back(tmp_path):
    scene = Scene()
    _lost(scene, "unavailable", "closed", "failed")
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("failed", "reassert"), got
    assert scene.env.admin_ips == (ADMIN,)


# ── юнит запустился посреди транзакции ───────────────────────────────────────
def test_a_unit_started_during_the_transaction_is_not_restarted(tmp_path):
    scene = Scene()
    scene.on("link.gw_link_apply", lambda **_: setattr(scene, "unit", "activating"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("retry", "still_applying"), got
    assert _restarts(scene) == 0, "перезапуск поверх запуска, вставшего посреди транзакции"


def test_a_unit_started_during_the_transaction_is_not_restarted_by_the_rollback(tmp_path):
    scene = Scene(link_how="restarted", link_after="none")
    scene.link_age(600)
    scene.on("link.gw_link_apply", lambda **_: setattr(scene, "unit", "activating"))
    st, _ = host_stand(tmp_path, scene)
    got: Any = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "no_handshake"), got
    assert _restarts(scene) == 0, "откат перезапустил юнит поверх идущего прогона"
