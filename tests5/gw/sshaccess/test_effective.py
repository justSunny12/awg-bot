"""Порты sshd по конфигу (`SshdOwner.effective`) на шлюзе: только чтение `sshd -T`.

Цена ошибки: отказ службы хоста показан как «sshd ничего не применит» или ломает чтение владельца (OMV) целиком.
"""
from __future__ import annotations

from tests5.kit import refused

from ._make import Scene, gw_ssh_stand, ssh


def test_the_owner_names_the_ports_sshd_would_apply(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(owner="omv", listening=(2200,)))
    got = ssh(st).owner()
    assert (got.kind, got.effective) == ("omv", [2200])


def test_a_refused_read_is_unknown_not_an_empty_list_and_the_owner_stays(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(owner="omv"))
    scene.refuse("host.sshd_effective")
    got = ssh(st).owner()
    assert got.effective is None, "«не узнать» стало ответом о портах"
    assert got.kind == "omv", "отказ чтения портов потерял владельца"


def test_reading_the_ports_calls_nothing_but_the_two_reads(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(owner="omv"))
    scene.journal.clear()
    ssh(st).owner()
    assert [op for op, _ in scene.journal] == ["host.sshd_owner", "host.sshd_effective"], \
        "чтение владельца и портов зовёт службу хоста сверх двух чтений"


def test_an_unknown_owner_is_still_a_refusal(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path)
    scene.owner = None
    e = refused(ssh(st).owner)
    assert (e.name, e.data.get("op")) == ("unavailable", "host.sshd_owner")
