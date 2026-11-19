"""Пир линка в ядре (`link_peer`): «интерфейса нет» и «не узнать» — разные ответы.

Цена ошибки: поиск рабочего конфига смены ключей, принявший «не узнать» за «интерфейса нет» (или наоборот), либо
дёргает линк по отказу чтения, либо не меряет вовсе, когда интерфейс линка пропал, — линк лежит без самовосстановления.
"""
from __future__ import annotations

import pytest

from tests5.kit import refused

from ._make import Scene, host_stand, refusal


def test_without_the_link_interface_in_the_kernel_the_peer_is_none(tmp_path):
    scene = Scene()
    scene.link_present = False
    st, _ = host_stand(tmp_path, scene)
    assert st.api.link_peer() is None


@pytest.mark.parametrize("peers", [0, 2])
def test_not_exactly_one_peer_is_none(tmp_path, peers):
    scene = Scene()
    scene.link_peers = peers
    st, _ = host_stand(tmp_path, scene)
    assert st.api.link_peer() is None


@pytest.mark.parametrize("code, why", [("unavailable", "connect"), ("timeout", ""), ("unavailable", "internal")])
def test_a_silent_host_is_a_refusal_of_the_common_form_not_none(tmp_path, code, why):
    scene = Scene()
    st, _ = host_stand(tmp_path, scene)
    scene.fail("iface.show", refusal("iface.show", code, why, ""))
    e = refused(st.api.link_peer)
    assert (e.name, e.data.get("via"), e.data.get("op"), e.data.get("code")) == \
        ("unavailable", "core", "iface.show", code), e.data
