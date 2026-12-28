"""Слова скрипта обвязки (адрес шлюза в локальной сети, пометка, роутер) в фактах такта после применения документа.

Цена ошибки: снимок после применения везёт новый отпечаток настроек с адресом прошлого такта — сервер считает документ
применённым, а адреса шлюза не знает: «Настройка роутера» до трёх минут пишет «неизвестен» сразу после включения VPN.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from ._make import LAN_ADDR, env_put, refusal
from .test_txn_prints import NEW_ADMIN, _seen, _tick, _ticked

NEW_ADDR = "192.0.2.77"


def _bare(tmp_path):
    """Такт прошёл, пока VPN за шлюзом был выключен: адреса нет."""
    st, scene = _ticked(tmp_path)
    scene.state = replace(scene.state, lan_addr=None, mark="unmarked")
    _tick(st)
    assert _seen(st).lan_addr is None
    return st, scene


def _ran(scene) -> None:
    scene.state = replace(scene.state, lan_addr=LAN_ADDR, mark="confirmed")


def test_an_applied_document_puts_the_new_words_of_the_plumbing_into_the_facts(tmp_path):
    st, scene = _bare(tmp_path)
    _ran(scene)
    assert st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).state == "ok"
    got = _seen(st)
    assert (got.lan_addr, got.mark) == (LAN_ADDR, "confirmed"), "адрес — прошлого такта"


def test_words_not_read_after_the_run_stay_as_they_were(tmp_path):
    st, scene = _bare(tmp_path)
    _ran(scene)
    scene.fail("link.gw_state", refusal("link.gw_state", "unavailable", "io", ""))
    assert st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).state == "ok"
    assert _seen(st).lan_addr is None
    _tick(st)
    assert _seen(st).lan_addr == LAN_ADDR, "такт не поправил"


def test_a_walk_begun_before_the_document_does_not_bring_the_old_words_back(tmp_path):
    st, scene = _bare(tmp_path)
    walk = st.api.probe()
    _ran(scene)
    assert st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).state == "ok"
    st.api.observed(walk)
    assert _seen(st).lan_addr == LAN_ADDR


@pytest.mark.parametrize("again", [False, True], ids=["quiet", "after-apply"])
def test_a_quiet_walk_writes_what_it_saw(tmp_path, again):
    st, scene = _bare(tmp_path)
    if again:
        st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    scene.state = replace(scene.state, lan_addr=NEW_ADDR)
    _tick(st)
    assert _seen(st).lan_addr == NEW_ADDR
