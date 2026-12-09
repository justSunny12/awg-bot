"""Перезапуск юнита обвязки, исход которого не узнан (вызов ушёл, ответа нет), и перезапуск при юните, который
запускается: сначала смотрим юнит — запускается или не узнать — своё не откатывать и не перезапускать; закончил не
`active` — отказ; стоит `active` — в транзакции один повтор, вне её — без повтора. Поздний `active` — «перевыставлено»
только после свидетельства, что перезапуск начат: служба хоста назвала срез своего вызова (`timeout{why: unit}`) или
юнит прочитан запускающимся.

Цена ошибки: включение VPN-транзита ставит пакеты минуты; служба хоста падает посреди `systemctl restart`, а задание
systemd идёт дальше — отказ, принятый за «юнит закончил неудачей», ведёт в откат со вторым перезапуском поверх
идущего прогона (dpkg убит посреди установки); «стоит `active`», принятое за «перезапущен», — ответ «применено» при
обвязке, не прошедшей по новым строкам, и снятый долг перевыставления.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.gw.host.model import REASSERT_GAP_S, REASSERT_WAIT_S, UNSURE, Stale

from ._make import ADMIN, LINK_KA, Scene, env_put, host_stand, link_conf, ran, refusal

NEW_ADMIN = "198.51.100.70"
# исход не узнан: обрыв и срок вызова у агента (`why: io`), а не срез службой хоста
UNSURE_CODES = [("unavailable", "closed"), ("unavailable", "io"), ("timeout", "io")]
POLL_S = 5                                   # опрос юнита — по докстроке сборки


def _lost(scene: Scene, code: str, why: str, after: str | None = None) -> None:
    """Перезапуск ушёл, ответа нет; `after` — каким юнит стоит отныне (`None` — прежним)."""
    scene.reasserts.append(refusal("link.gw_reassert", code, why, ""))
    if after is not None:
        scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", after))


def _restarts(scene: Scene) -> int:
    return scene.ops().count("link.gw_reassert")


def _owed(st: Any, scene: Scene) -> bool:
    """Долг виден тактом: окно открыто — `heal` перевыставляет поводом `repair`."""
    scene.clock.shift(seconds=REASSERT_GAP_S)
    return "repair" in st.api.heal(Stale()).reasserted


# ── «🚑» и такт ──────────────────────────────────────────────────────────────
def test_a_restart_cut_by_the_host_service_is_a_plain_timeout_without_a_wait(tmp_path):
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit", ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.reassert("repair")
    assert (got.state, got.why) == ("timeout", ""), got
    assert _restarts(scene) == 1 and not scene.sleeps


@pytest.mark.parametrize("code, why", UNSURE_CODES)
def test_an_unsure_restart_of_a_starting_unit_is_a_timeout_and_is_not_repeated(tmp_path, code, why):
    scene = Scene()
    _lost(scene, code, why, "activating")
    st, _ = host_stand(tmp_path, scene)
    got = st.api.reassert("repair")
    assert (got.state, got.why) == ("timeout", ""), got
    assert _restarts(scene) == 1


@pytest.mark.parametrize("code, why", UNSURE_CODES)
def test_an_unsure_restart_of_a_standing_unit_is_unsure_and_is_not_repeated(tmp_path, code, why):
    """Вне транзакции повтором служит следующий такт или человек: ни ожидания, ни второго перезапуска."""
    scene = Scene()
    _lost(scene, code, why)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.reassert("repair")
    assert (got.state, got.why) == ("timeout", UNSURE), got
    assert _restarts(scene) == 1, "повтор перезапуска вне транзакции"
    assert not scene.sleeps, "вне транзакции юнит ждали"


def test_an_unsure_restart_of_an_unread_unit_is_unsure(tmp_path):
    scene = Scene()
    _lost(scene, "unavailable", "closed", "")
    st, _ = host_stand(tmp_path, scene)
    got = st.api.reassert("repair")
    assert (got.state, got.why) == ("timeout", UNSURE), got


def test_an_unsure_restart_of_a_unit_that_ended_failed_is_failed(tmp_path):
    scene = Scene()
    _lost(scene, "unavailable", "closed", "failed")
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "failed"
    assert _restarts(scene) == 1


# ── транзакция ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, why", UNSURE_CODES)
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


@pytest.mark.parametrize("code, why", UNSURE_CODES)
def test_an_unsure_restart_twice_with_a_standing_unit_is_retry_and_keeps_the_debt(tmp_path, code, why):
    """Второй неузнанный при стоящем юните — не отказ (неузнанное отказом не называем) и не «перевыставлено» (поздний
    `active` без свидетельства начатого перезапуска — прежний прогон): ответ «ещё применяю», долг стоит."""
    scene = Scene()
    scene.reasserts.extend([refusal("link.gw_reassert", code, why, ""), refusal("link.gw_reassert", code, why, "")])
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("retry", "still_applying"), got
    assert scene.env.admin_ips == (NEW_ADMIN,), "откат после неузнанного исхода"
    assert _restarts(scene) == 2
    assert _owed(st, scene), "долг снят по позднему active без свидетельства перезапуска"


def test_an_unsure_outcome_is_not_waited_for_after_the_restart(tmp_path):
    """Второй перезапуск тоже без ответа, юнит после него `active`, потом запускается: по такому ожиданию ничего не
    решить (ответ всё равно «ещё применяю»), а замок применения держался бы до конца срока."""
    scene = Scene()
    scene.reasserts.extend([refusal("link.gw_reassert", "unavailable", "closed"),
                            refusal("link.gw_reassert", "unavailable", "closed")])

    def second(**_: Any) -> None:
        scene.unit_seq.extend(["active"] + ["activating"] * (REASSERT_WAIT_S // POLL_S + 2))
    scene.on("link.gw_reassert", lambda **_: scene.on("link.gw_reassert", second))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("retry", "still_applying"), got
    assert _restarts(scene) == 2
    assert not scene.sleeps, "после неузнанного исхода юнит ждали впустую"


def test_an_unsure_restart_in_the_transaction_with_a_failed_unit_rolls_back(tmp_path):
    scene = Scene()
    _lost(scene, "unavailable", "closed", "failed")
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("failed", "reassert"), got
    assert scene.env.admin_ips == (ADMIN,)


def test_an_unsure_restart_in_the_rollback_keeps_the_debt(tmp_path):
    scene = Scene()
    scene.reasserts.extend([ran("refused", why="nft_rejected"), refusal("link.gw_reassert", "unavailable", "closed"),
                            refusal("link.gw_reassert", "unavailable", "closed")])
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("failed", "reassert"), got
    assert scene.env.admin_ips == (ADMIN,)
    assert _owed(st, scene), "откат снял долг по позднему active без свидетельства перезапуска"


def test_a_unit_unread_before_the_restart_then_active_keeps_the_debt(tmp_path):
    """Юнит перед перезапуском не прочитан весь срок, потом `active`: перезапуска не было, юнит стоит по прежнему
    прогону — не «перевыставлено»."""
    scene = Scene()
    scene.on("link.gw_env_put", lambda **_: scene.unit_seq.extend([""] * (REASSERT_WAIT_S // POLL_S + 1)))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("retry", "still_applying"), got
    assert _restarts(scene) == 0
    assert _owed(st, scene), "долг снят без перезапуска"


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
