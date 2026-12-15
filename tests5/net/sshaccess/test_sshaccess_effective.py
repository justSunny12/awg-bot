"""Порты sshd по конфигу (`SshdOwner.effective`) на сервере.

Цена ошибки: отказ службы хоста показан как «sshd ничего не применит» (пустой список) или ломает чтение владельца
целиком — экран порта теряет и владельца, и то, что sshd возьмёт после перезапуска.
"""
from __future__ import annotations

from tests5.kit import refused

from ._make import Scene, sshaccess_stand


def test_the_owner_names_the_ports_sshd_would_apply(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(listening=(22,)))
    scene.effective = (2222, 22)
    got = st.api.owner()
    assert got.effective == [2222, 22], "порты по конфигу не те или не в порядке sshd"
    assert got.kind == "none"


def test_a_refused_read_is_unknown_not_an_empty_list_and_the_owner_stays(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(owner="generator"))
    scene.effective_refused = True
    got = st.api.owner()
    assert got.effective is None, "«не узнать» стало ответом о портах"
    assert got.kind == "generator", "отказ чтения портов потерял владельца"


def test_an_unknown_owner_is_still_a_refusal(tmp_path):
    st, _ = sshaccess_stand(tmp_path, Scene(owner=None))
    e = refused(st.api.owner)
    assert (e.name, e.data.get("op")) == ("unavailable", "host.sshd_owner")
