"""Постановка конфига линка как есть (`link_switch`): исход, которого агенту не узнать, — не отказ.

Цена ошибки: срок вызова вышел или вызов оборвался, а служба хоста — отдельный процесс — дописала новый конфиг;
смена ключей, принявшая это за «скрипт отказал и вернул прежний», стирает оба конфига перехода и отвечает серверу
отказом: шлюз на новых ключах, сервер на прежних, линк мёртв, возвращаться не на что.
"""
from __future__ import annotations

import pytest

from ._make import LINK_KA, LINK_TEXT, Scene, host_stand, link_conf, ran, refusal


@pytest.mark.parametrize("code, why", [("timeout", ""), ("unavailable", "io"), ("unavailable", "closed"),
                                       ("unavailable", "internal"), ("failed", "output")])
def test_an_unknown_outcome_of_the_switch_is_retry_unknown_not_failed(tmp_path, code, why):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.link_switch(link_conf(LINK_KA))
    assert (got.state, got.why) == ("retry", "unknown"), got


def test_a_script_cut_by_its_term_is_an_unknown_outcome(tmp_path):
    """Отката внутри постановки нет: служба хоста сняла скрипт, что он успел — осталось; живое сверяет вызывающий."""
    scene = Scene()
    scene.link_runs.append(ran("timeout", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.link_switch(link_conf(LINK_KA))
    assert (got.state, got.why) == ("retry", "unknown"), got


@pytest.mark.parametrize("code, why", [("invalid", "whitelist"), ("invalid", "shape"), ("denied", "class"),
                                       ("unavailable", "scripts"), ("failed", "read"), ("failed", "write"),
                                       ("failed", "spawn")])
def test_a_conf_refused_before_the_script_ran_is_failed_and_the_link_stays(tmp_path, code, why):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.link_switch(link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "link_refused"), got
    assert scene.link_text == LINK_TEXT


def test_a_repeat_after_an_unknown_outcome_that_did_land_is_ok(tmp_path):
    """Конфиг встал, хотя ответ не дошёл: повтор того же конфига — «без изменений», а не второй перезапуск."""
    scene = Scene()
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_link_apply", lambda **_: setattr(scene, "link_text", LINK_KA))
    scene.link_runs.append(refusal("link.gw_link_apply", "timeout", "", ""))
    assert st.api.link_switch(link_conf(LINK_KA)).state == "retry"
    got = st.api.link_switch(link_conf(LINK_KA))
    assert (got.state, got.how) == ("ok", "unchanged")
