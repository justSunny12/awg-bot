"""Постановки под замком применения вне документа: конфиг линка как есть (`link_switch`), линк сопряжения с карантином
(`quarantine_put`), полная обвязка после сопряжения (`install`), адрес второй стороны линка (`link_peer_put`).

Цена ошибки: смена ключей линка посреди применения документа — линк на смеси двух конфигов; сопряжение, ставящее
окружение из несуществующего юнита, — линк не поднимется; полная обвязка, ждущая задание вечно, — `awg-bot join`
висит; подсказка адреса, переписавшая конфиг, — после перезагрузки линк на непроверенном адресе.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import APPLYING, INSTALL_WAIT_S, NO_PEER
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.kernel.host.job import SLACK_S
from awgbot.core.job.model import WAIT_MAX
from tests5.kit import refused

from ._make import (CHANNEL_PORT, CLIENT, JOB, LINK_IF, LINK_KA, LINK_NET, LINK_TEXT, MOVED_IP, PEER_LAN, SRV_PUB,
                    Scene, behind, env_put, host_stand, link_conf, overtaken, ran, refusal)


def _busy(e):
    assert (e.name, e.data.get("why")) == ("busy", APPLYING), (e.name, e.data)


# ── link_switch ──────────────────────────────────────────────────────────────
def test_a_switch_puts_the_conf_as_is_with_the_unit_environment(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.link_switch(link_conf(LINK_KA))
    assert got.state == "ok" and scene.link_text == LINK_KA
    call = scene.calls("link.gw_link_apply")[0]
    assert wgconf.from_lines(call["conf"]) == LINK_KA and call["extra"] is None


def test_a_switch_while_joining_takes_the_environment_from_the_conf_itself(tmp_path):
    """Юнита при сопряжении ещё нет: окружение проверки — из самого конфига."""
    st, scene = host_stand(tmp_path)
    st.api.link_switch(link_conf(LINK_KA), joining=True)
    extra = scene.calls("link.gw_link_apply")[0]["extra"]
    assert extra is not None, "при сопряжении окружение проверки не передано"
    assert (extra.client_subnet, extra.peer_lan_nets) == (CLIENT, None)


def test_while_joining_the_rest_of_the_allowed_ips_are_the_peer_subnets(tmp_path):
    """`AllowedIPs` собрал сервер: подсеть пользователей первой, затем /30 линка и подсети соседей."""
    st, scene = host_stand(tmp_path)
    text = LINK_KA.replace(f"AllowedIPs = {CLIENT}, {LINK_NET}", f"AllowedIPs = {CLIENT}, {LINK_NET}, {PEER_LAN}")
    st.api.link_switch(link_conf(text), joining=True)
    extra = scene.calls("link.gw_link_apply")[0]["extra"]
    assert (extra.client_subnet, extra.peer_lan_nets) == (CLIENT, (PEER_LAN,))


def test_a_token_conf_while_joining_carries_no_environment(tmp_path):
    """Конфиг по токену — только /30 линка: вид проверки «сопряжение» служба хоста узнаёт по самому конфигу."""
    st, scene = host_stand(tmp_path)
    st.api.link_switch(link_conf(LINK_KA.replace(f"AllowedIPs = {CLIENT}, {LINK_NET}", f"AllowedIPs = {LINK_NET}")),
                       joining=True)
    extra = scene.calls("link.gw_link_apply")[0]["extra"]
    assert extra is None or (extra.client_subnet, extra.peer_lan_nets) == (None, None)


def test_a_switch_refused_by_the_script_is_failed_and_the_link_stays(tmp_path):
    scene = Scene()
    scene.link_runs.append(ran("refused", why="conf_rejected", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.link_switch(link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "link_refused")
    assert scene.link_text == LINK_TEXT


def test_a_switch_during_an_apply_waits_for_its_end(tmp_path):
    """Как в 4.2.0: смена конфига линка посреди применения документа не отказывает «занято», а встаёт за ним —
    смена ключей не теряет шаг из-за идущего применения."""
    st, scene = host_stand(tmp_path)
    box = behind(scene, "link.gw_env_put", lambda: st.api.link_switch(link_conf(LINK_KA)))
    st.api.apply(env_put(ADMIN_IPS="198.51.100.70"), None)
    assert box["alive"] is True and "link.gw_link_apply" not in box["early"], "смена конфига линка не ждала применения"
    box["thread"].join(10)
    assert not box["thread"].is_alive() and "error" not in box, box.get("error")
    assert overtaken(box) == [], f"смена конфига линка вошла в службу хоста посреди применения: {overtaken(box)}"
    assert "link.gw_link_apply" in scene.ops()


def test_a_switch_with_the_plumbing_held_by_the_host_is_busy(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.link_switch, link_conf(LINK_KA)))
    assert scene.link_text == LINK_TEXT


# ── quarantine_put ───────────────────────────────────────────────────────────
def test_the_join_link_goes_up_with_the_quarantine(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.quarantine_put(link_conf(LINK_KA), CHANNEL_PORT)
    assert got.state == "ok"
    call = scene.calls("link.gw_join")[0]
    assert wgconf.from_lines(call["conf"]) == LINK_KA and call["channel_port"] == CHANNEL_PORT


def test_a_refused_quarantine_is_failed(tmp_path):
    scene = Scene()
    scene.joins.append(ran("refused", why="quarantine_rejected", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.quarantine_put(link_conf(LINK_KA), CHANNEL_PORT).state == "failed"


# ── install ──────────────────────────────────────────────────────────────────
def test_the_full_plumbing_is_a_host_job_waited_for_by_polls(tmp_path):
    st, scene = host_stand(tmp_path, Scene(job_polls=2))
    got = st.api.install(CHANNEL_PORT, env_put())
    assert got.state == "ok"
    fin = scene.calls("link.gw_join_finish")[0]
    assert fin["channel_port"] == CHANNEL_PORT and fin["extra"].client_subnet == CLIENT
    waits = scene.calls("job.wait")
    assert len(waits) == 3 and all(w["id"] == JOB and 0 < w["seconds"] <= WAIT_MAX for w in waits)


def test_a_second_install_while_one_runs_is_busy(tmp_path):
    scene = Scene()
    scene.fail("link.gw_join_finish", refusal("link.gw_join_finish", "busy", "job", ""))
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.install, CHANNEL_PORT, env_put()))
    assert "job.wait" not in scene.ops()


def test_a_failed_job_is_failed(tmp_path):
    st, _ = host_stand(tmp_path, Scene(job_ran=ran("refused", why="pkg_install", text="DUMMY")))
    assert st.api.install(CHANNEL_PORT, env_put()).state == "failed"


def test_a_job_that_never_ends_is_given_up_after_its_ceiling(tmp_path):
    scene = Scene(job_polls=10_000)
    st, _ = host_stand(tmp_path, scene)
    start = scene.epoch()
    got = st.api.install(CHANNEL_PORT, env_put())
    assert got.state != "ok"
    waited = scene.epoch() - start
    # общее ожидание задания ядра (`kernel.host.wait`) добавляет к сроку договора свой запас `SLACK_S`
    assert INSTALL_WAIT_S <= waited <= INSTALL_WAIT_S + SLACK_S + WAIT_MAX, f"ждали {waited} с"


def test_an_install_given_up_waiting_is_retry_and_a_repeat_while_the_job_runs_is_busy(tmp_path):
    """Не дождались — задание идёт дальше само; повтор, пока оно идёт, второе не запускает."""
    scene = Scene(job_polls=10_000)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.install(CHANNEL_PORT, env_put())
    assert (got.state, got.why) == ("retry", "still_applying")
    assert scene.job_running, "задание снято вместе с ожиданием"
    _busy(refused(st.api.install, CHANNEL_PORT, env_put()))
    assert len(scene.calls("link.gw_join_finish")) == 2 and scene.job_running


# ── link_peer_put ────────────────────────────────────────────────────────────
def test_the_server_address_goes_into_the_kernel_without_touching_the_conf(tmp_path):
    st, scene = host_stand(tmp_path)
    assert st.api.link_peer_put(MOVED_IP, 51821) is True
    assert scene.peer_sets == [(LINK_IF, SRV_PUB, f"{MOVED_IP}:51821")]
    assert scene.link_text == LINK_TEXT
    assert not {"link.gw_link_apply", "iface.restart", "link.gw_reassert"} & set(scene.ops())


@pytest.mark.parametrize("peers", [0, 2])
def test_no_single_peer_is_no_peer_and_nothing_is_set(tmp_path, peers):
    st, scene = host_stand(tmp_path, Scene(link_peers=peers))
    e = refused(st.api.link_peer_put, MOVED_IP, 51821)
    assert (e.name, e.data.get("why")) == ("failed", NO_PEER)
    assert scene.peer_sets == []
